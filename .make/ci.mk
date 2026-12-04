# CI targets

.PHONY: ci ci-fix

# CI simulation
ci:
	dva ci full

ci-fix:
	@echo "Running CI with auto-fix..."
	make lint-fix
	make test-coverage
	@echo "CI with auto-fix completed!"
