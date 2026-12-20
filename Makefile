UV_RUN := uv run --locked --offline --no-sync
TOFU ?= tofu

.PHONY: help bootstrap doctor fmt fmt-check docs docs-check check package-check test configuration-check workflows-asset-check delegated-argo-asset-check network-asset-check database-asset-check metrics-check iac-pilot-check kind-baseline-check kind-recovery-qualification-check kind-perfeng-checkout-check kind-baseline-argo-check kind-plan-check pr-event-check verify supply-chain validate

help:
	@echo k8s-infrastructure engineering command surface
	@echo "  make bootstrap  Resolve the locked Python environment"
	@echo "  make doctor     Report the effective engineering toolchain"
	@echo "  make fmt        Format Python sources"
	@echo "  make fmt-check  Verify formatting without changing files"
	@echo "  make docs-check Validate documentation and repository policy"
	@echo "  make check      Run formatting, policy, linting and type checks"
	@echo "  make package-check  Verify offline installs and the packaged Python slice"
	@echo "  make test       Run offline pytest and check package coverage"
	@echo "  make configuration-check  Validate reviewed local infrastructure selections"
	@echo "  make workflows-asset-check  Verify official Argo Workflows bytes and namespace RBAC"
	@echo "  make delegated-argo-asset-check  Verify isolated consumer Argo asset bytes"
	@echo "  make network-asset-check  Verify pinned Cilium/Gateway assets and actual Helm render"
	@echo "  make database-asset-check  Verify pinned CNPG, Barman, cert-manager and kind storage assets"
	@echo "  make metrics-check  Strictly lint/render the verified-TLS resource metrics chart"
	@echo "  make iac-pilot-check  Format-check, validate and test the initialized kind module offline"
	@echo "  make kind-baseline-check  Validate and test the kind-baseline root with the initialized offline provider"
	@echo "  make kind-recovery-qualification-check  Validate and test the opt-in kind qualification root offline"
	@echo "  make kind-perfeng-checkout-check  Validate and test the registered three-node Perfeng root offline"
	@echo "  make kind-baseline-argo-check  Render and check the baseline Argo CD overlay from staged inputs offline"
	@echo "  make kind-plan-check  Exercise registered and legacy kind fixtures with the supplied KIND_TEST_JUST"
	@echo "  make pr-event-check  Validate issue linkage in the GitHub PR event"
	@echo "  make verify     Run all offline repository-local checks"
	@echo "  make supply-chain  Check the lock and known vulnerabilities"
	@echo "  make validate   Run complete non-live acceptance"

bootstrap:
	uv sync --locked --no-install-project

doctor:
	@echo "GNU Make $(MAKE_VERSION)"
	@python3 -B -S -m harness doctor

fmt:
	$(UV_RUN) ruff format .

fmt-check:
	$(UV_RUN) ruff format --check .

docs-check:
	$(UV_RUN) python -m scripts.repository_policy
	$(UV_RUN) python -B -m pytest -q --disable-socket -p no:cacheprovider \
		harness/tests/test_capacity_docs.py harness/tests/test_operator_quickstart.py harness/tests/test_runbook_commands.py

docs: docs-check

check: fmt-check docs-check
ifneq ($(wildcard .git),)
	$(UV_RUN) python -m harness check script-sprawl
	$(UV_RUN) python -m harness.complexity
endif
	$(UV_RUN) lint-imports --no-cache --no-logo harness/checkout.toml
	uv sync --check --locked --offline --no-install-project --inexact
	$(UV_RUN) ruff check .
	$(UV_RUN) ty check

package-check: fmt-check
	$(UV_RUN) ruff check --preview --select PLC2701 scripts clusters
	$(UV_RUN) ruff check --preview --select E4,E7,E9,F,B904,C901,SLF001,PLC2701,TID251,PLR0915,D1,T201,PLR0912,PLR0913,BLE001,S,FBT,SIM,UP,TID,PGH003,PGH004,RUF100 src
	$(UV_RUN) flake8 --isolated --disable-noqa --select CCR001 --max-cognitive-complexity 15 src
	$(UV_RUN) python -m unittest -v harness.tests.installable_package

test: export COVERAGE_FILE := $(CURDIR)/.local/coverage/.coverage
test:
	$(UV_RUN) coverage erase
	$(UV_RUN) coverage run --context=unit -m pytest -q -rs --disable-socket --unit-feedback -m "not integration"
	$(UV_RUN) coverage run --context=integration -m pytest -q -rs -m integration
	$(UV_RUN) coverage combine -q
	$(UV_RUN) coverage json --show-contexts -o .local/coverage/report.json
	$(UV_RUN) python -m harness.coverage_gate

configuration-check:
	$(UV_RUN) python -m scripts.configuration_check

workflows-asset-check: delegated-argo-asset-check network-asset-check database-asset-check
	$(UV_RUN) python -m scripts.workflows asset-check

delegated-argo-asset-check:
	$(UV_RUN) python -m scripts.delegated_argo asset-check

network-asset-check:
	$(UV_RUN) python -m scripts.network asset-check

database-asset-check:
	$(UV_RUN) python -m scripts.database asset-check

metrics-check:
	$(UV_RUN) python -m scripts.metrics_chart

iac-pilot-check:
	$(TOFU) -chdir=clusters/local-kind/iac-pilot fmt -check -recursive
	$(TOFU) -chdir=clusters/local-kind/iac-pilot validate
	$(TOFU) -chdir=clusters/local-kind/iac-pilot test

kind-baseline-check:
	$(TOFU) -chdir=clusters/local-kind/kind-baseline fmt -check -recursive
	$(TOFU) -chdir=clusters/local-kind/kind-baseline validate
	$(TOFU) -chdir=clusters/local-kind/kind-baseline test

kind-recovery-qualification-check:
	$(TOFU) -chdir=clusters/local-kind/kind-recovery-qualification fmt -check -recursive
	$(TOFU) -chdir=clusters/local-kind/kind-recovery-qualification validate
	$(TOFU) -chdir=clusters/local-kind/kind-recovery-qualification test

kind-perfeng-checkout-check:
	$(TOFU) -chdir=clusters/local-kind/kind-perfeng-checkout fmt -check -recursive
	$(TOFU) -chdir=clusters/local-kind/kind-perfeng-checkout validate
	$(TOFU) -chdir=clusters/local-kind/kind-perfeng-checkout test

kind-baseline-argo-check:
	@test -n "$$KIND_BASELINE_KUBECTL" && test -n "$$KIND_BASELINE_ARGO_INSTALL" || { echo 'Set KIND_BASELINE_KUBECTL and KIND_BASELINE_ARGO_INSTALL to the staged input paths.' >&2; exit 1; }
	$(UV_RUN) python -m unittest discover -s tests -p test_kind_baseline_argocd.py -v

kind-plan-check:
	@test -n "$$KIND_TEST_JUST" || { echo 'Set KIND_TEST_JUST to the absolute path to the pinned just binary.' >&2; exit 1; }
	@for script in clusters/local-kind/registered-kind/run.sh clusters/local-kind/registered-kind/lib/*.sh; do \
		bash -n "$$script" || exit; \
	done
	$(UV_RUN) python -m pytest -n 2 --max-worker-restart=0 -q -rs tests/test_kind_just*.py

pr-event-check:
	$(UV_RUN) python -m scripts.repository_policy --pr-event

verify: export UV_OFFLINE := 1
verify: check test configuration-check metrics-check package-check

# pip-audit prints a vulnerability verdict even in dry-run mode. Surface
# only its errors and let uv report the single real advisory result.
supply-chain:
	uv lock --check
	@pins=$$(uv export --locked --offline --all-groups --all-extras --no-emit-project --no-header --quiet) || exit 1; \
	test -n "$$pins" || { echo "Empty locked export" >&2; exit 1; }; \
	report=$$(printf '%s\n' "$$pins" | uv run --locked --isolated --only-group audit pip-audit \
		--dry-run --require-hashes --disable-pip -r /dev/stdin 2>&1) || \
		{ printf '%s\n' "$$report" >&2; exit 1; }; \
	echo "Locked export hash preflight passed"
	uv audit --locked

validate: verify supply-chain
