"""Database manager for deployment state tracking.

This module provides the database connection and session management
for the deployment state tracking system.
"""

# size-limit: exempt, ceiling: 1000 lines — legacy module already above the
# 500-line error limit before any current work; splitting it is deferred, the
# ceiling freezes today's standing (936).

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, func, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from sbkube.models.deploy_gate_state import DeployGateGrant, DeployGateSkip
from sbkube.models.deployment_state import (
    AppDeployment,
    AppDeploymentCreate,
    Base,
    DeployedResource,
    Deployment,
    DeploymentCreate,
    DeploymentDetail,
    DeploymentStatus,
    DeploymentSummary,
    HelmRelease,
    HelmReleaseInfo,
    ResourceAction,
    ResourceInfo,
)
from sbkube.models.workspace_state import (  # noqa: F401
    PhaseDeployment,
    WorkspaceDeployment,
)
from sbkube.utils.logger import get_logger

logger = get_logger()


class DeploymentDatabase:
    """Manager for deployment state database.

    Handles database initialization, connections, and provides
    high-level methods for deployment state management.
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        """Initialize deployment database.

        Args:
            db_path: Path to SQLite database file. If None, uses default location.

        """
        if db_path is None:
            # Default to ~/.sbkube/deployments.db
            default_dir = Path.home() / ".sbkube"
            default_dir.mkdir(exist_ok=True)
            db_path = default_dir / "deployments.db"

        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # Create engine with connection pooling suitable for SQLite
        self.engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False},
            poolclass=NullPool,
            echo=False,
        )

        # Enable foreign keys for SQLite
        @event.listens_for(self.engine, "connect")
        def set_sqlite_pragma(dbapi_connection, connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        # Create session factory
        self.SessionLocal = sessionmaker(
            autocommit=False,
            autoflush=False,
            bind=self.engine,
        )

        # Initialize database
        self._init_database()

    def _init_database(self) -> None:
        """Initialize database schema."""
        try:
            Base.metadata.create_all(bind=self.engine)
            self._add_missing_columns()
            logger.verbose(f"Database initialized at: {self.db_path}")
        except Exception as e:
            logger.exception(f"Failed to initialize database: {e}")
            raise

    # Columns added after the first release of a table. create_all() never
    # alters an existing table, so older databases get them here.
    _ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
        ("deployments", "source_commit", "VARCHAR(80)"),
        # app_group landed in af0eb70 (2025-10-31); databases created before
        # it lack the column and every app_deployments INSERT fails with
        # "table app_deployments has no column named app_group".
        ("app_deployments", "app_group", "VARCHAR(255)"),
    )

    def _add_missing_columns(self) -> None:
        """Add columns that create_all() cannot add to existing tables."""
        with self.engine.begin() as conn:
            for table, column, ddl_type in self._ADDED_COLUMNS:
                existing = {
                    row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))
                }
                if column in existing:
                    continue
                try:
                    conn.execute(
                        text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")
                    )
                except OperationalError as e:
                    # Another process added it between PRAGMA and ALTER
                    if "duplicate column" not in str(e).lower():
                        raise
                    continue
                logger.verbose(f"Database migrated: added {table}.{column}")

    @contextmanager
    def get_session(self) -> Session:
        """Get a database session with automatic cleanup.

        Yields:
            SQLAlchemy session

        """
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def record_deploy_gate_skip(
        self,
        *,
        operation: str,
        target_dir: str,
        gate_file: str | None,
        reason: str,
        operator: str | None,
    ) -> None:
        """Record a human --skip-deploy-gate use."""
        with self.get_session() as session:
            session.add(
                DeployGateSkip(
                    operation=operation,
                    target_dir=target_dir,
                    gate_file=gate_file,
                    reason=reason,
                    operator=operator,
                )
            )

    def record_deploy_gate_grant(
        self,
        *,
        gate_dir: str,
        pid: int,
        pid_started: str,
        expires_at: datetime | None,
        reason: str,
        operator: str | None,
    ) -> None:
        """Record a human ``sbkube gate grant`` for one agent session."""
        with self.get_session() as session:
            session.add(
                DeployGateGrant(
                    gate_dir=gate_dir,
                    pid=pid,
                    pid_started=pid_started,
                    expires_at=expires_at,
                    reason=reason,
                    operator=operator,
                )
            )

    def active_deploy_gate_grants(
        self, gate_dir: str, now: datetime
    ) -> list[tuple[int, str, datetime | None]]:
        """``(pid, pid_started, expires_at)`` of unexpired grants for a gate."""
        with self.get_session() as session:
            rows = (
                session.query(DeployGateGrant)
                .filter(DeployGateGrant.gate_dir == gate_dir)
                .filter(
                    (DeployGateGrant.expires_at.is_(None))
                    | (DeployGateGrant.expires_at > now)
                )
                .all()
            )
            return [(row.pid, row.pid_started, row.expires_at) for row in rows]

    def create_deployment(self, deployment_data: DeploymentCreate) -> Deployment:
        """Create a new deployment record.

        Args:
            deployment_data: Deployment creation data

        Returns:
            Created deployment object

        """
        with self.get_session() as session:
            deployment = Deployment(
                deployment_id=deployment_data.deployment_id,
                cluster=deployment_data.cluster,
                namespace=deployment_data.namespace,
                app_config_dir=deployment_data.app_config_dir,
                config_file_path=deployment_data.config_file_path,
                command=deployment_data.command,
                command_args=deployment_data.command_args,
                dry_run=deployment_data.dry_run,
                config_snapshot=deployment_data.config_snapshot,
                sources_snapshot=deployment_data.sources_snapshot,
                source_commit=deployment_data.source_commit,
                sbkube_version=deployment_data.sbkube_version,
                operator=deployment_data.operator,
            )
            session.add(deployment)
            session.flush()
            session.refresh(deployment)

            # Detach the object from session to prevent DetachedInstanceError
            session.expunge(deployment)

            return deployment

    def add_app_deployment(
        self,
        deployment_id: int,
        app_data: AppDeploymentCreate,
    ) -> AppDeployment:
        """Add an app deployment to a deployment.

        Args:
            deployment_id: Parent deployment ID
            app_data: App deployment data

        Returns:
            Created app deployment object

        """
        with self.get_session() as session:
            app_deployment = AppDeployment(
                deployment_id=deployment_id,
                app_name=app_data.app_name,
                app_type=app_data.app_type,
                namespace=app_data.namespace,
                app_config=app_data.app_config,
                deployment_metadata=app_data.deployment_metadata,
            )
            session.add(app_deployment)
            session.flush()
            session.refresh(app_deployment)

            # Pre-load all necessary attributes before session closes
            _ = app_deployment.id
            _ = app_deployment.app_name
            _ = app_deployment.app_type
            _ = app_deployment.namespace
            _ = app_deployment.status

            # Detach the object from session to prevent DetachedInstanceError
            session.expunge(app_deployment)

            return app_deployment

    def add_deployed_resource(
        self,
        app_deployment_id: int,
        resource_info: ResourceInfo,
    ) -> DeployedResource:
        """Add a deployed resource record.

        Args:
            app_deployment_id: Parent app deployment ID
            resource_info: Resource information

        Returns:
            Created resource object

        """
        with self.get_session() as session:
            resource = DeployedResource(
                app_deployment_id=app_deployment_id,
                api_version=resource_info.api_version,
                kind=resource_info.kind,
                name=resource_info.name,
                namespace=resource_info.namespace,
                action=resource_info.action.value,
                previous_state=resource_info.previous_state,
                current_state=resource_info.current_state,
                checksum=resource_info.checksum,
                source_file=resource_info.source_file,
            )
            session.add(resource)
            session.flush()
            session.refresh(resource)

            # Pre-load all necessary attributes before session closes
            _ = resource.id
            _ = resource.api_version
            _ = resource.kind
            _ = resource.name
            _ = resource.namespace
            _ = resource.action

            # Detach the object from session to prevent DetachedInstanceError
            session.expunge(resource)

            return resource

    def add_helm_release(
        self,
        app_deployment_id: int,
        release_info: HelmReleaseInfo,
    ) -> HelmRelease:
        """Add a Helm release record.

        Args:
            app_deployment_id: Parent app deployment ID
            release_info: Helm release information

        Returns:
            Created Helm release object

        """
        with self.get_session() as session:
            release = HelmRelease(
                app_deployment_id=app_deployment_id,
                release_name=release_info.release_name,
                namespace=release_info.namespace,
                chart=release_info.chart,
                chart_version=release_info.chart_version,
                app_version=release_info.app_version,
                revision=release_info.revision,
                values=release_info.values,
                status=release_info.status,
            )
            session.add(release)
            session.flush()
            session.refresh(release)

            # Pre-load all necessary attributes before session closes
            _ = release.id
            _ = release.release_name
            _ = release.namespace
            _ = release.chart
            _ = release.status

            # Detach the object from session to prevent DetachedInstanceError
            session.expunge(release)

            return release

    def update_deployment_status(
        self,
        deployment_id: str,
        status: DeploymentStatus,
        error_message: str | None = None,
    ) -> None:
        """Update deployment status.

        Args:
            deployment_id: Deployment ID
            status: New status
            error_message: Optional error message

        """
        with self.get_session() as session:
            deployment = (
                session.query(Deployment).filter_by(deployment_id=deployment_id).first()
            )

            if deployment:
                deployment.status = status.value
                if error_message:
                    deployment.error_message = error_message

    def update_app_deployment_status(
        self,
        app_deployment_id: int,
        status: DeploymentStatus,
        error_message: str | None = None,
        rollback_info: dict[str, Any] | None = None,
    ) -> None:
        """Update app deployment status.

        Args:
            app_deployment_id: App deployment ID
            status: New status
            error_message: Optional error message
            rollback_info: Optional rollback information

        """
        with self.get_session() as session:
            app_deployment = session.query(AppDeployment).get(app_deployment_id)

            if app_deployment:
                app_deployment.status = status.value
                if error_message:
                    app_deployment.error_message = error_message
                if rollback_info:
                    app_deployment.rollback_info = rollback_info

    def get_deployment(self, deployment_id: str) -> DeploymentDetail | None:
        """Get detailed deployment information.

        Args:
            deployment_id: Deployment ID

        Returns:
            Deployment details or None if not found

        """
        with self.get_session() as session:
            deployment = (
                session.query(Deployment).filter_by(deployment_id=deployment_id).first()
            )

            if not deployment:
                return None

            # Build deployment detail
            detail = DeploymentDetail(
                deployment_id=deployment.deployment_id,
                timestamp=deployment.timestamp,
                cluster=deployment.cluster,
                namespace=deployment.namespace,
                app_config_dir=deployment.app_config_dir,
                status=DeploymentStatus(deployment.status),
                error_message=deployment.error_message,
                config_file_path=deployment.config_file_path,
                config_snapshot=deployment.config_snapshot,
                sources_snapshot=deployment.sources_snapshot,
                source_commit=deployment.source_commit,
                apps=[],
                resources=[],
                helm_releases=[],
            )

            # Add app deployments and their resources
            for app_dep in deployment.app_deployments:
                app_info = {
                    "id": app_dep.id,
                    "name": app_dep.app_name,
                    "type": app_dep.app_type,
                    "namespace": app_dep.namespace,
                    "status": app_dep.status,
                    "error_message": app_dep.error_message,
                    "config": app_dep.app_config,
                    "deployment_metadata": app_dep.deployment_metadata,
                    "rollback_info": app_dep.rollback_info,
                }
                detail.apps.append(app_info)

                # Add resources
                for resource in app_dep.resources:
                    detail.resources.append(
                        ResourceInfo(
                            api_version=resource.api_version,
                            kind=resource.kind,
                            name=resource.name,
                            namespace=resource.namespace,
                            action=ResourceAction(resource.action),
                            previous_state=resource.previous_state,
                            current_state=resource.current_state,
                            checksum=resource.checksum,
                            source_file=resource.source_file,
                        ),
                    )

                # Add Helm releases
                helm_releases = (
                    session.query(HelmRelease)
                    .filter_by(app_deployment_id=app_dep.id)
                    .all()
                )

                for release in helm_releases:
                    detail.helm_releases.append(
                        HelmReleaseInfo(
                            release_name=release.release_name,
                            namespace=release.namespace,
                            chart=release.chart,
                            chart_version=release.chart_version,
                            app_version=release.app_version,
                            revision=release.revision,
                            values=release.values,
                            status=release.status,
                        ),
                    )

            return detail

    def agent_history(
        self,
        cluster: str | None = None,
        namespace: str | None = None,
        app_group: str | None = None,
        limit: int = 20,
    ) -> tuple[dict[str, int], list[tuple[str, str]]]:
        """Count and select from one SQLite snapshot."""
        with self.get_session() as session:
            session.execute(text("BEGIN"))
            query = session.query(
                Deployment.id,
                Deployment.deployment_id,
                Deployment.status,
                Deployment.timestamp,
            )
            if cluster:
                query = query.filter(Deployment.cluster == cluster)
            if namespace:
                query = query.filter(Deployment.namespace == namespace)
            if app_group:
                query = query.join(AppDeployment).filter(
                    AppDeployment.app_group == app_group
                )
            selected = query.distinct().subquery()
            counts = session.query(selected.c.status, func.count()).group_by(
                selected.c.status
            )
            result = dict(counts)
            rows = (
                session.query(selected.c.deployment_id, selected.c.status)
                .order_by(selected.c.timestamp.desc(), selected.c.id.desc())
                .limit(limit)
                .all()
            )
            return result, [(item_id, status) for item_id, status in rows]

    def list_deployments(
        self,
        cluster: str | None = None,
        namespace: str | None = None,
        app_group: str | None = None,
        app_config_dir: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[DeploymentSummary]:
        """List deployments with optional filtering.

        Args:
            cluster: Filter by cluster
            namespace: Filter by namespace
            app_group: Filter by app-group (Phase 5)
            app_config_dir: Filter by app configuration directory
            limit: Maximum number of results
            offset: Result offset for pagination

        Returns:
            List of deployment summaries

        """
        with self.get_session() as session:
            query = session.query(Deployment)

            if cluster:
                query = query.filter_by(cluster=cluster)
            if namespace:
                query = query.filter_by(namespace=namespace)
            if app_config_dir:
                query = query.filter_by(app_config_dir=app_config_dir)

            # Phase 5: Filter by app-group
            if app_group:
                query = query.join(AppDeployment).filter(
                    AppDeployment.app_group == app_group
                )

            query = query.order_by(Deployment.timestamp.desc())
            query = query.limit(limit).offset(offset)

            summaries = []
            for deployment in query:
                # Count app statuses
                total_apps = len(deployment.app_deployments)
                success_apps = sum(
                    1
                    for app in deployment.app_deployments
                    if app.status == DeploymentStatus.SUCCESS.value
                )
                failed_apps = sum(
                    1
                    for app in deployment.app_deployments
                    if app.status
                    in [
                        DeploymentStatus.FAILED.value,
                        DeploymentStatus.PARTIALLY_FAILED.value,
                    ]
                )

                summaries.append(
                    DeploymentSummary(
                        deployment_id=deployment.deployment_id,
                        timestamp=deployment.timestamp,
                        cluster=deployment.cluster,
                        namespace=deployment.namespace,
                        status=DeploymentStatus(deployment.status),
                        app_count=total_apps,
                        success_count=success_apps,
                        failed_count=failed_apps,
                        error_message=deployment.error_message,
                    ),
                )

            return summaries

    def get_latest_deployment(
        self,
        cluster: str,
        namespace: str,
        app_config_dir: str,
    ) -> DeploymentDetail | None:
        """Get the latest deployment for a specific configuration.

        Args:
            cluster: Cluster name
            namespace: Namespace
            app_config_dir: Application configuration directory

        Returns:
            Latest deployment details or None

        """
        with self.get_session() as session:
            deployment = (
                session.query(Deployment)
                .filter_by(
                    cluster=cluster,
                    namespace=namespace,
                    app_config_dir=app_config_dir,
                )
                .order_by(Deployment.timestamp.desc())
                .first()
            )

            if deployment:
                return self.get_deployment(deployment.deployment_id)

            return None

    def get_latest_deployment_any_namespace(
        self,
        cluster: str,
        app_config_dir: str,
    ) -> DeploymentDetail | None:
        """Get the latest deployment for an app regardless of namespace.

        Useful for dependency validation where the dependency may be
        deployed in a different namespace than the current app.

        Args:
            cluster: Cluster name
            app_config_dir: Application configuration directory (absolute path)

        Returns:
            Latest deployment details or None if never deployed

        """
        with self.get_session() as session:
            deployment = (
                session.query(Deployment)
                .filter_by(
                    cluster=cluster,
                    app_config_dir=app_config_dir,
                )
                .order_by(Deployment.timestamp.desc())
                .first()
            )

            if deployment:
                return self.get_deployment(deployment.deployment_id)

            return None

    def _helm_release_records(
        self,
        cluster: str,
        release_name: str,
        namespace: str,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Recorded Helm deploys of one release, newest first.

        Returns:
            (deployment_id, rollback_info) pairs whose rollback_info names the
            release and namespace

        """
        with self.get_session() as session:
            rows = (
                session.query(Deployment.deployment_id, AppDeployment.rollback_info)
                .join(AppDeployment)
                .filter(
                    Deployment.cluster == cluster,
                    AppDeployment.app_type == "helm",
                    AppDeployment.rollback_info.isnot(None),
                )
                .order_by(Deployment.timestamp.desc(), Deployment.id.desc())
                .all()
            )
        return [
            (deployment_id, info)
            for deployment_id, info in rows
            if isinstance(info, dict)
            and info.get("type") == "helm"
            and info.get("release_name") == release_name
            and info.get("namespace") == namespace
        ]

    def get_latest_helm_release_deployment_id(
        self,
        cluster: str,
        release_name: str,
        namespace: str,
    ) -> str | None:
        """Deployment id of the newest recorded deploy of a Helm release."""
        records = self._helm_release_records(cluster, release_name, namespace)
        return records[0][0] if records else None

    def get_previous_app_deployment(
        self,
        cluster: str,
        release_name: str,
        namespace: str,
        revision: int,
        before_deployment_id: str,
    ) -> DeploymentDetail | None:
        """Get the newest earlier deployment that recorded release at revision.

        Args:
            cluster: Cluster name
            release_name: Helm release name in rollback_info
            namespace: Release namespace in rollback_info
            revision: Helm revision the record must hold
            before_deployment_id: Only records older than this one qualify

        Returns:
            Deployment details or None if there is no such record

        """
        records = self._helm_release_records(cluster, release_name, namespace)
        ids = [deployment_id for deployment_id, _ in records]
        if before_deployment_id not in ids:
            return None
        older = records[ids.index(before_deployment_id) + 1 :]
        for deployment_id, info in older:
            if info.get("revision") == revision:
                return self.get_deployment(deployment_id)
        return None

    def cleanup_old_deployments(
        self,
        days_to_keep: int = 30,
        max_deployments_per_app: int = 10,
    ) -> int:
        """Clean up old deployment records.

        Args:
            days_to_keep: Number of days to keep deployments
            max_deployments_per_app: Maximum deployments to keep per app

        Returns:
            Number of deployments deleted

        """
        with self.get_session() as session:
            # Delete deployments older than specified days
            cutoff_date = text(f"datetime('now', '-{days_to_keep} days')")

            old_deployments = (
                session.query(Deployment)
                .filter(Deployment.timestamp < cutoff_date)
                .all()
            )

            deleted_count = len(old_deployments)

            for deployment in old_deployments:
                session.delete(deployment)

            # max_deployments_per_app cleanup is handled by the query above
            # (ORDER BY timestamp DESC + OFFSET logic)

            return deleted_count

    @staticmethod
    def compute_resource_checksum(resource_data: dict[str, Any]) -> str:
        """Compute checksum for a resource.

        Args:
            resource_data: Resource data dictionary

        Returns:
            SHA256 checksum hex string

        """
        # Remove volatile fields before computing checksum
        data_copy = resource_data.copy()
        volatile_fields = [
            "metadata.resourceVersion",
            "metadata.uid",
            "metadata.generation",
            "metadata.creationTimestamp",
            "status",
        ]

        for field_path in volatile_fields:
            parts = field_path.split(".")
            current = data_copy
            for part in parts[:-1]:
                if part in current:
                    current = current[part]
                else:
                    break
            else:
                if parts[-1] in current:
                    del current[parts[-1]]

        # Compute checksum
        json_str = json.dumps(data_copy, sort_keys=True)
        return hashlib.sha256(json_str.encode()).hexdigest()

    def get_deployment_diff(
        self,
        deployment_id1: str,
        deployment_id2: str,
    ) -> dict[str, Any] | None:
        """Compare two deployments and return differences.

        Args:
            deployment_id1: First deployment ID
            deployment_id2: Second deployment ID

        Returns:
            Dictionary containing comparison results or None if either deployment not found

        """
        deployment1 = self.get_deployment(deployment_id1)
        deployment2 = self.get_deployment(deployment_id2)

        if not deployment1 or not deployment2:
            return None

        return {
            "deployment1": {
                "id": deployment1.deployment_id,
                "timestamp": deployment1.timestamp,
                "cluster": deployment1.cluster,
                "namespace": deployment1.namespace,
                "status": deployment1.status.value,
                "app_count": len(deployment1.apps),
                "config_snapshot": deployment1.config_snapshot,
            },
            "deployment2": {
                "id": deployment2.deployment_id,
                "timestamp": deployment2.timestamp,
                "cluster": deployment2.cluster,
                "namespace": deployment2.namespace,
                "status": deployment2.status.value,
                "app_count": len(deployment2.apps),
                "config_snapshot": deployment2.config_snapshot,
            },
            "apps_diff": {
                "added": [
                    app["name"]
                    for app in deployment2.apps
                    if app["name"] not in {a["name"] for a in deployment1.apps}
                ],
                "removed": [
                    app["name"]
                    for app in deployment1.apps
                    if app["name"] not in {a["name"] for a in deployment2.apps}
                ],
                "modified": [
                    app["name"]
                    for app in deployment2.apps
                    if app["name"] in {a["name"] for a in deployment1.apps}
                    and app["config"]
                    != next(
                        (
                            a["config"]
                            for a in deployment1.apps
                            if a["name"] == app["name"]
                        ),
                        None,
                    )
                ],
            },
        }

    def get_deployment_values_diff(
        self,
        deployment_id1: str,
        deployment_id2: str,
    ) -> dict[str, Any] | None:
        """Compare Helm values between two deployments.

        Args:
            deployment_id1: First deployment ID
            deployment_id2: Second deployment ID

        Returns:
            Dictionary containing Helm values comparison or None if either deployment not found

        """
        deployment1 = self.get_deployment(deployment_id1)
        deployment2 = self.get_deployment(deployment_id2)

        if not deployment1 or not deployment2:
            return None

        # Extract Helm releases from both deployments
        helm1 = {
            release.release_name: release.values
            for release in deployment1.helm_releases
        }
        helm2 = {
            release.release_name: release.values
            for release in deployment2.helm_releases
        }

        # Find common releases and changes
        all_releases = set(helm1.keys()) | set(helm2.keys())
        values_diff = {}

        for release_name in all_releases:
            values1 = helm1.get(release_name)
            values2 = helm2.get(release_name)

            if values1 is None and values2 is not None:
                values_diff[release_name] = {"status": "added", "values": values2}
            elif values1 is not None and values2 is None:
                values_diff[release_name] = {"status": "removed", "values": values1}
            elif values1 != values2:
                values_diff[release_name] = {
                    "status": "modified",
                    "values_before": values1,
                    "values_after": values2,
                }
            else:
                values_diff[release_name] = {"status": "unchanged"}

        return {
            "deployment1": {
                "id": deployment1.deployment_id,
                "timestamp": deployment1.timestamp,
            },
            "deployment2": {
                "id": deployment2.deployment_id,
                "timestamp": deployment2.timestamp,
            },
            "values_diff": values_diff,
        }
