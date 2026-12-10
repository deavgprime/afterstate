GO ?= go
.PHONY: test vet fmt quality tidy publication
publication:
	python3 tests/quality/publication.py
fmt:
	test -z "$$(gofmt -l $$(git ls-files '*.go'))"
vet:
	$(GO) vet ./...
test:
	$(GO) test -race -shuffle=on ./...
tidy:
	$(GO) mod tidy -diff
	$(GO) mod verify
quality: publication fmt vet test tidy

build:
	CGO_ENABLED=0 $(GO) build -trimpath -buildvcs=false -o dist/afterstate ./cmd/afterstate
