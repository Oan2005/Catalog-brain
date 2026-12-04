.PHONY: setup up up-supabase down logs migrate revision tenant test lint

setup:
	cp -n .env.example .env || true

up:
	docker compose up --build -d

up-supabase:
	docker compose -f docker-compose.supabase.yml up --build -d

down:
	docker compose down

logs:
	docker compose logs -f api

migrate:
	docker compose run --rm migrate alembic upgrade head

revision:
	docker compose run --rm migrate alembic revision -m "$(m)"

tenant:
	docker compose run --rm api python -m app.cli create-tenant --name "$(name)" --slug "$(slug)"

test:
	pytest -q

lint:
	ruff check . && ruff format --check .
