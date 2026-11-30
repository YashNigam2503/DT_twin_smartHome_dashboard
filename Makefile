.PHONY: up down test demo clean

up:
	docker compose up --build

down:
	docker compose down

test:
	pytest twin/tests

demo:
	REPLAY_START="2016-04-01 00:00:00" REPLAY_END="2016-04-15 00:00:00" REPLAY_SPEED="3600" docker compose up --build

clean:
	docker compose down -v

