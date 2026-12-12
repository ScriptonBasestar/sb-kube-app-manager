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
	root=$$(pwd -P); \
	case "$$DEPLOYMENT_DEFINER" in /*) ;; *) echo "Absolute deployment checkout required" >&2; exit 1;; esac; \
	cd "$$DEPLOYMENT_DEFINER"; \
	top=$$(git rev-parse --show-toplevel); \
	head=$$(git rev-parse HEAD); \
	dirty=$$(git status --porcelain --untracked-files=all); \
	[ "$$top" = "$$DEPLOYMENT_DEFINER" ] && [ "$$head" = "5766ea84892bd2ea430e5e7044f7ca07ef9b0a84" ] && [ -z "$$dirty" ] || \
		{ echo "Expected a clean, pinned deployment-definer checkout at its absolute root" >&2; exit 1; }; \
	uv run --locked --no-sync --offline python -m scripts.check check-consumer-delivery "$$DELIVERY_RECORD" \
		--consumer "$$root" --engineering "$$ENGINEERING_DEFINER" \
		--product sb-kube-app-manager --component sbkube --component-type cli --language python
