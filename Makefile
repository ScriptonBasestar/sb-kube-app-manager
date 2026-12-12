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
	check_checkout() { \
		repo=$$1; pin=$$2; \
		case "$$repo" in /*) ;; *) echo "Absolute checkout path required" >&2; exit 1;; esac; \
		top=$$(git -C "$$repo" rev-parse --show-toplevel); \
		head=$$(git -C "$$repo" rev-parse HEAD); \
		dirty=$$(git -C "$$repo" status --porcelain --untracked-files=all); \
		[ "$$top" = "$$repo" ] && [ "$$head" = "$$pin" ] && [ -z "$$dirty" ] || { echo "Expected clean checkout $$repo at $$pin" >&2; exit 1; }; \
	}; \
	engineering_pin=$$(jq -er '.contract.revision' engineering.json); \
	check_checkout "$$ENGINEERING_DEFINER" "$$engineering_pin"; \
	check_checkout "$$DEPLOYMENT_DEFINER" 41b27bfa507c9616b0cbd8e67565b509ccf52dbf; \
	uv run --offline --no-project python "$$ENGINEERING_DEFINER/scripts/check.py" --consumer "$$root"; \
	revision=$$(git rev-parse HEAD); \
	case "$$DELIVERY_RECORD" in /*) record=$$DELIVERY_RECORD;; *) record="$$root/$$DELIVERY_RECORD";; esac; \
	jq -e --arg rev "$$revision" --slurpfile eng engineering.json \
		'.product == "sb-kube-app-manager" and .source.repository == "sb-kube-app-manager" and .source.revision == $$rev and .component == {"id":"sbkube","type":"cli"} and any($$eng[0].components[]; .id == "sbkube" and .type == "cli" and (.languages | index("python") != null))' \
		"$$record" >/dev/null || { echo "Expected sbkube CLI evidence for $$revision" >&2; exit 1; }; \
	cd "$$DEPLOYMENT_DEFINER"; \
	uv run --locked --no-sync --offline python -m scripts.check check-component-delivery "$$record"
