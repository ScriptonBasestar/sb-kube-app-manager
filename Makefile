# sbkube Makefile
# Main Makefile - imports all targets from .make/ directory

# Include all Makefile fragments
include .make/help.mk
include .make/install.mk
include .make/dev.mk
include .make/build.mk
include .make/test.mk
include .make/lint.mk
include .make/ci.mk
include .make/status.mk
include .make/clean.mk

# Optional offline conformance only. No release, install or cluster access.
.PHONY: check-component-delivery
check-component-delivery: check-structure
	@set -eu; \
	: "$${ENGINEERING_DEFINER:?set trusted engineering checkout}" "$${DEPLOYMENT_DEFINER:?set trusted delivery checkout}" "$${DELIVERY_RECORD:?set component delivery JSON}"; \
	pin=5f078d0e044303096c15700eed018ab9acaf11db; \
	launcher="$$DEPLOYMENT_DEFINER/scripts/consumer.py"; \
	expected=$$(git --no-replace-objects -C "$$DEPLOYMENT_DEFINER" rev-parse --verify "$$pin:scripts/consumer.py"); \
	actual=$$(git hash-object --no-filters "$$launcher"); \
	[ "$$actual" = "$$expected" ] || { echo "Unpinned deployment launcher" >&2; exit 1; }; \
	uv run --offline --no-project python -I "$$launcher" "$$pin" --product sb-kube-app-manager --component sbkube --language python --record "$$DELIVERY_RECORD"
