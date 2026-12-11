GO ?= go
PYTHON ?= python3
GOLANGCI ?= golangci-lint

.PHONY: build fmt vet lint test coverage fuzz schemas python python-package python-inspect python-harbor integration clone quality tidy workflows cross-build reproducible platform-inspect platform-harbor

build:
	CGO_ENABLED=0 $(GO) build -trimpath -buildvcs=false -o dist/afterstate ./cmd/afterstate

fmt:
	test -z "$$(gofmt -l audit cmd internal)"

vet:
	$(GO) vet ./...

lint:
	$(GOLANGCI) run ./...

test:
	$(GO) test -race -shuffle=on ./...

coverage:
	mkdir -p dist
	$(GO) test -coverprofile=dist/coverage.out ./audit
	$(GO) tool cover -func=dist/coverage.out | awk '/^total:/ { if (($$3 + 0) < 85) exit 1; found=1 } END { if (!found) exit 1 }'

fuzz:
	$(GO) test ./audit -run='^$$' -fuzz='^FuzzDecodeEvidence$$' -fuzztime=10s -parallel=2
	$(GO) test ./audit -run='^$$' -fuzz='^FuzzCloneEvidence$$' -fuzztime=10s -parallel=2

schemas: build
	$(PYTHON) tests/quality/formats.py --binary dist/afterstate

python: build
	ruff check examples tests python
	ruff format --check examples tests python
	$(PYTHON) tests/quality/fixture_tests.py
	$(PYTHON) tests/quality/integration_tests.py
	$(PYTHON) tests/quality/release_tests.py
	$(PYTHON) tests/quality/platform_tests.py
	$(PYTHON) tests/quality/inspect_workflow_tests.py
	$(PYTHON) tests/quality/harbor_workflow_tests.py
	$(PYTHON) tests/quality/application_tests.py --binary dist/afterstate
	PYTHONPATH=python/src $(PYTHON) -m unittest discover -s python/tests -p test_runtime.py -q
	PYTHONPATH=python/src $(PYTHON) -m unittest discover -s python/tests -p test_process.py -q
	PYTHONPATH=python/src $(PYTHON) -m unittest discover -s python/tests -p test_ownership.py -q
	PYTHONPATH=python/src $(PYTHON) -m unittest discover -s python/tests -p test_harbor_transfer.py -q
	PYTHONPATH=python/src $(PYTHON) -m unittest discover -s python/tests -p test_admission.py -q
	PYTHONPATH=python/src $(PYTHON) -m unittest discover -s python/tests -p test_live.py -q
	PYTHONPATH=python/src $(PYTHON) -m unittest discover -s python/tests -p test_recovery_guidance.py -q

python-package: build
	$(PYTHON) -m build --no-isolation --wheel --sdist --outdir dist/python
	$(PYTHON) tests/quality/python_package_tests.py --binary dist/afterstate --wheel dist/python/haawklabs_afterstate-0.1.0.dev0-py3-none-any.whl --sdist dist/python/haawklabs_afterstate-0.1.0.dev0.tar.gz --evidence examples/evidence/reset-clean.json

python-harbor:
	PYTHONPATH=python/src $(PYTHON) tests/quality/harbor_provider_tests.py
	PYTHONPATH=python/src $(PYTHON) tests/quality/harbor_preflight_tests.py
	PYTHONPATH=python/src $(PYTHON) tests/quality/harbor_wrapper_tests.py

python-inspect: build
	PYTHONPATH=python/src $(PYTHON) tests/quality/inspect_consumer_tests.py
	PYTHONPATH=python/src $(PYTHON) tests/quality/inspect_gate_tests.py

platform-inspect: build
	$(PYTHON) tests/integration/platforms/inspect_runner.py --binary dist/afterstate

platform-harbor: build
	$(PYTHON) tests/integration/platforms/harbor_runner.py --binary dist/afterstate

integration: build
	$(PYTHON) tests/integration/docker.py --binary dist/afterstate

clone: build
	docker --host unix:///var/run/docker.sock build -t afterstate-criu:4.3.1 tests/integration/criu
	$(PYTHON) tests/integration/criu/run.py --binary dist/afterstate
	$(PYTHON) tests/integration/criu/cancellation.py --binary dist/afterstate

tidy:
	$(GO) mod tidy -diff
	$(GO) mod verify

workflows:
	actionlint .github/workflows/*.yml
	zizmor --offline .github/workflows

cross-build:
	$(PYTHON) tests/quality/builds.py --go $(GO) --cross

reproducible:
	$(PYTHON) tests/quality/builds.py --go $(GO) --reproducible

quality: publication fmt vet lint test coverage tidy python python-package schemas fuzz cross-build reproducible

publication:
	$(PYTHON) tests/quality/publication.py
