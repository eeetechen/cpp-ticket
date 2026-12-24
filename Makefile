.PHONY: build build-frontend build-backend dev-backend dev-frontend test clean

BINARY := bin/cpp-ticket

build: build-frontend build-backend

build-frontend:
	cd web && pnpm install --frozen-lockfile || pnpm install
	cd web && pnpm run build
	touch web/dist/.gitkeep

build-backend:
	mkdir -p bin
	go build -trimpath -ldflags="-s -w" -o $(BINARY) ./cmd/cpp-ticket

dev-backend:
	go run ./cmd/cpp-ticket --no-browser

dev-frontend:
	cd web && pnpm run dev

test:
	go test -race ./...

clean:
	rm -rf bin web/dist/*
	touch web/dist/.gitkeep
