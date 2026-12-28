______________________________________________________________________

## type: User Guide audience: End User, Developer topics: [migration, upgrade, breaking-changes] llm_priority: medium last_updated: 2026-02-25

# SBKube Migration Guide

Comprehensive guide for migrating SBKube configuration across different versions.

______________________________________________________________________

## TL;DR

- Run `sbkube version` to check the installed package. For this checkout, see `project.version` in [pyproject.toml](../../pyproject.toml).
- Check [published releases](https://pypi.org/project/sbkube/#history) before choosing an upgrade target.
- **Major Changes**: v0.11.0 (unified apply workflow), v0.10.0 (unified config), v0.7.1 (cluster global values)
- **Migration Path**: Manual conversion to unified `sbkube.yaml` (v0.11.0 기준)
- **Recommended Format**: `sbkube.yaml` (unified config)
- **Related**: [Config Schema](config-schema.md)

> **⚠️ Important**: Starting with v0.10.0, the legacy configuration format (`sources.yaml` + `config.yaml`) is
> deprecated. Convert to the new unified format (`sbkube.yaml`) manually. Starting with v0.11.0, multi-phase deployment
> is handled through `sbkube apply -f sbkube.yaml`.

______________________________________________________________________

## Quick Migration (v0.11.0+)

Back up the original files, then [map the settings and apps](#configuration-mapping) into
`sbkube.yaml` by hand. Check the selected cluster context before previewing the result.

```bash
sbkube apply -f sbkube.yaml --dry-run
```

For legacy file checks and phase selection, see the [general procedure](#general-migration-process).

______________________________________________________________________

## Table of Contents

- [Overview](#overview)
- [General Migration Process](#general-migration-process)
- [Version-Specific Guides](#version-specific-guides)
  - [Migration to v0.11.0 (Unified Apply Workflow)](#migration-to-v0110)
  - [Migration to v0.10.0 (Unified Config)](#migration-to-v0100)
  - [Migration to v0.9.0 (Multi-Phase)](#migration-to-v090)
  - [Migration to v0.7.1](#migration-to-v071)
  - [Migration to v0.7.0](#migration-to-v070)
  - [Migration to v0.6.1](#migration-to-v061)
  - [Migration to v0.6.0](#migration-to-v060)
  - [Migration to v0.5.0](#migration-to-v050)
- [Label Migration Guide](#label-migration-guide)
- [Breaking Changes Summary](#breaking-changes-summary)
- [FAQ](#faq)

______________________________________________________________________

## Overview

SBKube follows semantic versioning with clear upgrade paths between releases. Each major or minor version may introduce
breaking changes that require configuration migration.

### Version History

| Version | Release Date | Major Changes                                                    |
| ------- | ------------ | ---------------------------------------------------------------- |
| v0.11.0 | 2026-02-25   | Unified apply workflow for multi-phase deployments               |
| v0.10.0 | 2025-02-04   | Unified config (sbkube.yaml), recursive executor, rollback_scope |
| v0.9.0  | 2025-01-20   | Early multi-phase deployment support                             |
| v0.7.1  | 2025-01-06   | Cluster global values, helm_label_injection, error handling      |
| v0.7.0  | 2025-01-03   | LLM output integration                                           |
| v0.6.1  | 2025-01-03   | Enhanced error handling                                          |
| v0.6.0  | 2024-12-15   | State management, helm format                                    |
| v0.5.0  | 2024-11-01   | Working directory consolidation                                  |
| v0.4.x  | 2024-09-01   | Initial stable release                                           |

______________________________________________________________________

## General Migration Process

### Migration to v0.11.0

Use [apply](../../sbkube/commands/apply.py) for both single-phase and multi-phase configurations.
The [migrate command](../../sbkube/commands/migrate.py) handles Helm field ownership.
It does not convert configuration files.

### Pre-Migration Checklist

1. Check the [installed version](#q-how-do-i-check-my-current-version) and review the
   [release history](../../CHANGELOG.md) for changes between your starting and target versions.
1. Preserve a separate backup of the original configuration and any state you need to restore.
1. For a split configuration, [validate](../../sbkube/commands/validate.py) each legacy file before conversion.

   ```bash
   sbkube validate sources.yaml
   sbkube validate config.yaml
   ```

### Migration Steps

1. Follow the [configuration mapping](#configuration-mapping) and check the resulting
   [schema](config-schema.md).
1. Run the [unified preview](#quick-migration-v0110). To preview a single phase and its dependencies,
   replace `p2-data` with a phase from your configuration.

   ```bash
   sbkube apply -f sbkube.yaml --phase p2-data --dry-run
   ```

### Post-Migration Verification

Run `sbkube doctor` to diagnose the environment. Check the preview against the intended
cluster, namespace, apps and phases before deploying. For source changes follow the
[development checks](../04-development/README.md).

## Version-Specific Guides

The sections below describe changes at the named releases. For current commands,
use the [general procedure](#general-migration-process).

### Migration to v0.10.0

**Release Date**: 2025-02-04 **Type**: Major Release **Breaking Changes**: Configuration format (backward compatible
with warnings)

#### What's New

- **Unified Configuration**: Single `sbkube.yaml` file replaces `sources.yaml` + `config.yaml`
- **Recursive Executor**: Support for nested phases with settings inheritance
- **Rollback Scope**: Control rollback at app, phase, or deployment level
- **Migration Method**: Manual conversion from legacy files to unified `sbkube.yaml`

#### Migration Steps

Follow the [general procedure](#general-migration-process) to back up, convert and preview the files.
The mapping below describes what to copy into the unified file.

**Archive legacy files (optional)**

After verifying the migration:

```bash
# Backup first
mkdir legacy-backup
mv sources.yaml config.yaml legacy-backup/

# Or for legacy phase format
mv legacy-phase.yaml legacy-backup/
```

#### Configuration Mapping

| Legacy Format        | Unified Format                   |
| -------------------- | -------------------------------- |
| `sources.yaml`       | `settings:` section              |
| `config.yaml`        | `apps:` section                  |
| `legacy-phase.yaml`  | `metadata:` + `phases:` sections |
| `helm_repos:` (list) | `settings.helm_repos:` (dict)    |
| `repos:`             | `settings.helm_repos:`           |

#### New Features in v0.10.0

**1. Settings Inheritance**

```yaml
settings:
  namespace: default  # Global default

phases:
  p1-prod:
    settings:
      namespace: production  # Phase override
    apps:
      nginx:
        namespace: nginx-ns  # App override (highest priority)
```

**2. Rollback Scope**

```yaml
settings:
  on_failure: rollback
  rollback_scope: phase  # app | phase | all
```

**3. Execution Order**

```yaml
settings:
  execution_order: apps_first  # apps_first | phases_first
```

______________________________________________________________________

### Migration to v0.9.0

**Release Date**: 2025-01-20 **Type**: Feature Release **Breaking Changes**: None

#### What's New

- **Multi-Phase Support**: Deployment orchestration via unified apply workflow
- **Parallel Execution**: Execute phases and apps in parallel
- **App Group Dependencies**: Define dependencies between app groups

See [Config Schema](config-schema.md) for details.

______________________________________________________________________

### Migration to v0.7.1

**Release Date**: 2025-01-06 **Type**: Feature Release **Breaking Changes**: None

#### New Features

**1. Cluster Global Values**

Add cluster-level values that apply to all Helm apps:

```yaml
# sources.yaml
kubeconfig: ~/.kube/config
kubeconfig_context: prod-cluster

# New in v0.7.1: Cluster global values
cluster_values_file: cluster-values.yaml  # External file (lowest priority)
global_values:  # Inline values (higher priority)
  global:
    environment: production
    monitoring:
      enabled: true
```

**Values Priority** (low to high):

1. `cluster_values_file` - External YAML file
1. `global_values` - Inline in sources.yaml
1. App-specific `values` files

**Migration Steps**:

1. **(Optional)** Create `cluster-values.yaml` for cluster-wide settings:

   ```yaml
   # cluster-values.yaml
   global:
     storageClass: local-path
     timezone: Asia/Seoul
   ```

1. **(Optional)** Add `cluster_values_file` or `global_values` to `sources.yaml`:

   ```yaml
   # sources.yaml
   cluster_values_file: cluster-values.yaml
   global_values:
     global:
       environment: production
   ```

1. For the legacy configuration, compare the rendered chart values with the cluster settings
   in `sources.yaml` beside the app configuration. The [template command](../../sbkube/commands/template.py)
   reads cluster global values from that file even when you specify `-f sbkube.yaml`.
   Matching output does not verify the conversion. Keep the original files until you have
   independently checked how the target configuration supplies these values.

**See:** [config-schema.md](config-schema.md), [examples/cluster-global-values/](../../examples/cluster-global-values/)

**2. helm_label_injection Control**

Disable automatic label injection for strict Helm charts:

```yaml
# config.yaml
apps:
  authelia:
    type: helm
    chart: authelia/authelia
    helm_label_injection: false  # New in v0.7.1
```

**When to use**:

- Charts with strict schema validation (e.g., Authelia)
- Charts that reject unknown labels
- Apps where you want manual label control

**Default**: `true` (labels injected automatically)

**Migration Steps**:

1. Check if you have apps failing with "unknown field" errors

1. Add `helm_label_injection: false` to those apps

1. Preview the converted example before redeploying.

   ```bash
   sbkube apply -f sbkube.yaml --app authelia --dry-run
   ```

**3. Enhanced Error Messages**

No migration needed. Improved error messages for:

- Helm deployment timeouts (shows troubleshooting steps)
- Ctrl+C interruptions (shows status check commands)

**Example error message**:

```
❌ Helm deployment timed out after 300 seconds (5 minutes).

Possible causes:
  - Pod image pull is slow or failing
  - Pod is failing health checks
  - Insufficient cluster resources

Troubleshooting:
  1. Check pod status: kubectl get pods -n auth
  2. Check pod logs: kubectl logs -n auth <pod-name>
  3. Describe pod: kubectl describe pod -n auth <pod-name>
  4. Increase timeout: add 'timeout: 10m' to app config
```

#### Backward Compatibility

✅ **Fully backward compatible** with v0.7.0 and v0.6.x configurations.

- `cluster_values_file` and `global_values` are optional
- `helm_label_injection` defaults to `true` (existing behavior)
- All existing configs work without changes

#### Recommended Actions

1. Review new features in [CHANGELOG.md](../../CHANGELOG.md#071---2025-01-06)
1. Consider using cluster global values for multi-app clusters
1. Update configs for apps with strict schemas

______________________________________________________________________

### Migration to v0.7.0

**Release Date**: 2025-01-03 **Type**: Feature Release **Breaking Changes**: None

#### New Features

**LLM-Friendly Output System**

- `--format` option: `human`, `llm`, `json`, `yaml`
- `SBKUBE_OUTPUT_FORMAT` environment variable
- 80-90% token savings for LLM agents

**Migration Steps**:

No migration needed. New feature is opt-in.

**Usage**:

```bash
# LLM-optimized output
sbkube --format llm apply
sbkube --format llm status

# JSON output
sbkube --format json status

# Environment variable
export SBKUBE_OUTPUT_FORMAT=llm
sbkube apply
```

**See:** [llm-friendly-output.md](../02-features/llm-friendly-output.md)

______________________________________________________________________

### Migration to v0.6.1

**Release Date**: 2025-01-03 **Type**: Bug Fix Release **Breaking Changes**: None

#### Improvements

- Enhanced error handling and classification
- Better deployment failure messages
- Context-aware suggestions

______________________________________________________________________

### Migration to v0.5.0

**Major Change**: Working directory consolidation to `.sbkube/`

#### Directory Structure Change

**Before (v0.4.x)**:

```
project/
├── charts/          # Helm charts
├── repos/           # Git repositories
├── build/           # Build output
├── rendered/        # Template output
├── config.yaml
└── sources.yaml
```

**After (v0.5.0+)**:

```
project/
├── .sbkube/         # All working directories consolidated
│   ├── charts/      # Helm charts
│   ├── repos/       # Git repositories
│   ├── build/       # Build output
│   └── rendered/    # Template output
├── config.yaml
└── sources.yaml
```

#### Migration Steps

**Option 1: Automatic Migration**

```bash
# Create .sbkube directory
mkdir -p .sbkube

# Move existing directories
[ -d charts ] && mv charts .sbkube/
[ -d repos ] && mv repos .sbkube/
[ -d build ] && mv build .sbkube/
[ -d rendered ] && mv rendered .sbkube/

# Update .gitignore
echo ".sbkube/" >> .gitignore
```

**Option 2: Clean Regeneration**

```bash
# Remove old directories
rm -rf charts repos build rendered

# Update .gitignore
echo ".sbkube/" >> .gitignore

# Regenerate (automatically creates in .sbkube/)
sbkube prepare
sbkube build
```

#### CI/CD Updates

Update pipeline scripts that reference old paths:

**Before**:

```yaml
- name: Check rendered files
  run: ls -la rendered/
```

**After**:

```yaml
- name: Check rendered files
  run: ls -la .sbkube/rendered/
```

______________________________________________________________________

### Migration to v0.6.0

**Major Changes**:

- Helm chart format simplification
- CLI option renaming
- State management introduction

#### 1. Helm Chart Format

**Before (v0.2.x-v0.5.x)**:

```yaml
apps:
  grafana:
    type: helm
    repo: grafana        # ❌ Separate repo field
    chart: grafana       # ❌ Chart name only
    version: "10.1.2"
```

**After (v0.6.0+)**:

```yaml
apps:
  grafana:
    type: helm
    chart: grafana/grafana    # ✅ Combined repo/chart format
    version: "10.1.2"
```

#### 2. CLI Options Renamed

| Old (v0.5.x) | New (v0.6.0+) | Purpose | |--------------|---------------|---------| | `--env` | `--profile` |
Environment profile selection | | `--sources` | `--source` | Source configuration file |

**Example**:

```bash
# Before
sbkube deploy --env production --sources sources.yaml

# After
sbkube deploy --profile production --source sources.yaml
```

#### 3. State Management

New state tracking system introduced:

```bash
# Check deployment state
sbkube status

# Force rebuild with state reset
sbkube build --force

# View state history
sbkube state history
```

#### Manual Migration

```bash
# 1) Back up current files
cp <path>/sources.yaml <path>/sources.yaml.bak
cp <path>/config.yaml <path>/config.yaml.bak

# 2) After manual conversion, preview the unified file
sbkube apply -f <path>/sbkube.yaml --dry-run
```

수동 전환 시 다음 항목을 확인하세요:

1. Back up original files to `.backup`
1. Convert `repo:` + `chart:` → `chart: repo/chart`
1. Update deprecated field names
1. Validate new format

______________________________________________________________________

### Migration to v0.6.1

**Major Changes**:

- LLM-friendly output formatting
- Enhanced command base class
- Improved error messages

#### New Features (No Breaking Changes)

1. **LLM Output Support**:

   ```bash
   # Human-readable (default)
   sbkube status

   # LLM-optimized output
   sbkube status --format llm

   # JSON output
   sbkube status --format json
   ```

1. **Enhanced Commands**: All commands now support:

   - `--quiet` for minimal output
   - `--format` for output formatting
   - Better error context

No configuration migration required for v0.6.1.

______________________________________________________________________

## Label Migration Guide

### Overview

SBKube v0.6.1+ automatically injects labels into all Kubernetes resources deployed via sbkube (Helm, YAML, Action,
Kustomize). This enables proper app-group classification and status tracking via `sbkube status --by-group`.

**Important**: Existing kubectl-deployed resources are **not affected**. Labels are only injected for new deployments
via sbkube.

### Automatic Label Injection

When you deploy applications using sbkube, labels are automatically added:

```yaml
metadata:
  labels:
    app.kubernetes.io/managed-by: sbkube
    sbkube.io/app-group: app_000_infra_network
    sbkube.io/app-name: traefik
  annotations:
    sbkube.io/deployment-id: dep_20250131_143022
    sbkube.io/deployed-at: 2025-01-31T14:30:22Z
    sbkube.io/deployed-by: archmagece
```

**Requirements**:

- Application directory must follow naming pattern: `app_XXX_category_subcategory`
- Example: `app_000_infra_network/traefik/`

### Disabling Label Injection for Strict Schema Charts (v0.7.1+)

Some Helm charts (e.g., Authelia, cert-manager) use strict schema validation and reject
`commonLabels`/`commonAnnotations`. For these charts, you can disable automatic label injection:

**config.yaml**:

```yaml
apps:
  authelia:
    type: helm
    chart: authelia/authelia
    helm_label_injection: false  # Disable automatic label injection
    values:
      - authelia.yaml
```

**Alternative: Add labels via values file** (optional):

```yaml
# authelia.yaml
labels:  # Use chart's native label support
  app.kubernetes.io/managed-by: sbkube
  sbkube.io/app-group: app_405_security_auth
  sbkube.io/app-name: authelia
```

**Impact**:

- `sbkube status`: App tracking still works via State DB and name patterns
- `sbkube history`: State DB-based tracking (fully functional)
- `sbkube rollback`: State DB-based rollback (fully functional)

**Why it works**: SBKube uses a priority-based classification system:

1. Labels (sbkube.io/app-group) - Recommended
1. **State DB** - Falls back when labels are disabled
1. Release name pattern - `app_XXX_*` matching
1. Namespace pattern - `app_XXX_*` matching

**When to disable**:

- Charts with strict schema validation (Authelia, cert-manager, some operator charts)
- Charts that don't support `commonLabels`/`commonAnnotations`
- OCI registry charts with limited customization

**Error symptoms**:

```
Error: values don't meet the specifications of the schema(s):
  authelia:
    - at '': additional properties 'commonAnnotations', 'commonLabels' not allowed
```

### Migration Path

#### For Manual kubectl Users (Existing Resources)

If you have existing resources deployed directly with `kubectl apply`, they won't be automatically relabeled. To enable
proper status tracking:

**Option 1: Re-deploy via sbkube** (Recommended)

```bash
# Create sbkube config for existing resources
sbkube init

# Add your apps to config.yaml
# Then re-deploy
sbkube --profile production apply
```

**Option 2: Manual Label Patching** (For non-sbkube resources)

If you want to label existing resources without re-deploying:

```bash
# Add labels to existing deployment
kubectl patch deployment myapp -n default \
  -p '{"metadata":{"labels":{"sbkube.io/app-group":"app_000_infra_network","sbkube.io/app-name":"myapp","app.kubernetes.io/managed-by":"sbkube"}}}'

# Add labels to existing statefulset
kubectl patch statefulset mydb -n default \
  -p '{"metadata":{"labels":{"sbkube.io/app-group":"app_010_database","sbkube.io/app-name":"postgres","app.kubernetes.io/managed-by":"sbkube"}}}'
```

**Option 3: Using kustomize to Add Labels** (For multiple resources)

Create a `kustomization.yaml`:

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization

resources:
  - deployment.yaml
  - service.yaml

commonLabels:
  app.kubernetes.io/managed-by: sbkube
  sbkube.io/app-group: app_000_infra_network
  sbkube.io/app-name: myapp
```

Then apply:

```bash
kubectl apply -k .
```

#### For Helm Users

If you deployed via Helm directly:

```bash
# Upgrade existing Helm release with sbkube labels
helm upgrade myrelease ./chart \
  --set-string commonLabels.app\\.kubernetes\\.io/managed-by=sbkube \
  --set-string commonLabels.sbkube\\.io/app-group=app_000_infra_network \
  --set-string commonLabels.sbkube\\.io/app-name=myapp
```

Or use sbkube for future deployments:

```bash
# Configure in config.yaml
apps:
  myapp:
    type: helm
    chart: myrepo/myapp

# Deploy with labels
sbkube apply
```

### Verifying Labels

Check that resources have the correct labels:

```bash
# Check deployment labels
kubectl get deployment -n default -o jsonpath='{.items[0].metadata.labels}'

# View with app-group classification
sbkube status --by-group

# Check specific app-group
sbkube status app_000_infra_network
```

### Label Classification Priority

When `sbkube status` groups releases, it uses this priority:

1. **`sbkube.io/app-group` label** (most reliable)
1. State DB records from previous sbkube deployments
1. Release/resource name pattern matching (`app_XXX_...`)
1. Namespace name pattern matching

### FAQ

**Q: Do I need to relabel existing resources?**

A: No, existing resources continue to work. Labels are only needed for proper `sbkube status --by-group` grouping and
cluster status tracking.

**Q: Can I mix sbkube and kubectl deployments?**

A: Yes! Non-sbkube resources without labels will appear in `unmanaged_releases` in status output.

**Q: What if my app directory doesn't follow `app_XXX_*` naming?**

A: Labels won't be injected. Consider renaming your directory to match the pattern, or manually add labels.

**Q: How do I remove sbkube labels?**

A: Use kubectl patch to remove specific labels:

```bash
kubectl patch deployment myapp --type='json' -p='[{"op": "remove", "path": "/metadata/labels/sbkube.io~1app-group"}]'
```

______________________________________________________________________

## Breaking Changes Summary

### v0.6.0 Breaking Changes

1. **Configuration Format**:

   - `repo` + `chart` fields → single `chart: repo/chart`
   - Removed deprecated `chart_patches` (use `overrides`)

1. **CLI Options**:

   - `--env` → `--profile`
   - `--sources` → `--source`

1. **Working Directory**:

   - Inherited from v0.5.0: `.sbkube/` consolidation

### v0.5.0 Breaking Changes

1. **Directory Structure**:

   - All working directories moved to `.sbkube/`
   - Simplified `.gitignore` requirements

1. **Default Paths**:

   - `template` output: `rendered/` → `.sbkube/rendered/`
   - `build` output: `build/` → `.sbkube/build/`

______________________________________________________________________

## FAQ

### Q: How do I check my current version?

```bash
sbkube version
```

### Q: Can I skip versions during upgrade?

Review the breaking changes for every intervening release. Follow the applicable conversion steps and preview the result before deploying.

### Q: What if migration fails?

Keep the failed configuration and error details. Compare against the backup, correct the mapping
and repeat the [preview](#quick-migration-v0110). If you need to revert, follow the rollback guidance below.

### Q: How to handle OCI registries?

**Before (v0.5.x)**:

```yaml
apps:
  browserless:
    repo: browserless
    chart: browserless-chrome
```

**After (v0.6.0+)**:

```yaml
apps:
  browserless:
    chart: browserless/browserless-chrome
```

With `sources.yaml`:

```yaml
helm_sources:
  browserless:
    type: oci
    url: oci://tccr.io/truecharts
```

### Q: Multiple apps with same chart?

This works fine - apps are distinguished by their key:

```yaml
apps:
  redis-cache:
    chart: grafana/loki    # Same chart
  redis-queue:
    chart: grafana/loki    # Different app name
```

### Q: How to rollback a migration?

Preserve the current configuration and state before restoring the matching backup.
Check compatibility with the installed version and review the preview before applying.
Restoring local files does not undo changes already made to a cluster.

### Q: CI/CD pipeline updates needed?

Yes, if your pipelines reference:

- File paths (charts/, repos/, etc.)
- CLI options (--env vs --profile)
- Output locations

Update scripts to use new paths and options.

______________________________________________________________________

## Troubleshooting

### Issue: "Unknown field 'repo'"

**Cause**: Using old format in v0.6.0+

**Solution**: Combine repo and chart:

```yaml
# Wrong
repo: grafana
chart: grafana

# Correct
chart: grafana/grafana
```

### Issue: "Chart not found in repository"

**Cause**: Missing repository definition

**Solution**: Ensure `sources.yaml` contains:

```yaml
helm_sources:
  grafana:
    type: helm
    url: https://grafana.github.io/helm-charts
```

### Issue: Migration command not found

Check `sbkube version` and `sbkube --help` in the environment you intend to use.
For configuration conversion, follow the [manual steps](#general-migration-process).

### Issue: State database errors

Preserve the database and record the exact error before attempting recovery.
[Doctor](../../sbkube/commands/doctor.py) checks the environment and does not rebuild the database.

## Need Help?

- **Documentation**: [docs/](../)
- **Examples**: [examples/](../../examples/)
- **Issues**: [GitHub Issues](https://github.com/ScriptonBasestar/sb-kube-app-manager/issues)
- **Changelog**: [CHANGELOG.md](../../CHANGELOG.md)
