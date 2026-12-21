-include .env

SSH_HOST ?= strato
REMOTE_DIR := ~/prod/SOHO
LOCAL_IMG_DIR := soho_c3_images
TIMELAPSE_OUT := timelapse/soho_c3_timelapse.mp4
TIMELAPSE_SCALE ?= 0.0000231481
TIMELAPSE_MIN_DURATION ?= 0.04
TIMELAPSE_MAX_DURATION ?= 3.0
TIMELAPSE_FPS ?= 30
TIMELAPSE_CRF ?= 23
TIMELAPSE_CODEC ?= hevc
TIMELAPSE_ARGS ?=

.PHONY: deploy check fetch-images fetch-timelapse timelapse

check:
	ssh $(SSH_HOST) 'command -v docker >/dev/null 2>&1 && echo "docker: ok" || echo "docker: MISSING"'
	ssh $(SSH_HOST) 'docker compose version >/dev/null 2>&1 && echo "docker compose: ok" || echo "docker compose: MISSING"'

deploy: check
	ssh $(SSH_HOST) 'mkdir -p $(REMOTE_DIR)'
	rsync -az --delete \
		--exclude '.git/' \
		--exclude 'soho_c3_images/' \
		--exclude 'logs/' \
		--exclude 'timelapse/' \
		--exclude '__pycache__/' \
		./ $(SSH_HOST):$(REMOTE_DIR)/
	ssh $(SSH_HOST) 'cd $(REMOTE_DIR) && docker compose up -d --build'

fetch-images:
	mkdir -p $(LOCAL_IMG_DIR)
	rsync -az $(SSH_HOST):$(REMOTE_DIR)/soho_c3_images/ $(LOCAL_IMG_DIR)/

fetch-timelapse:
	mkdir -p timelapse
	rsync -az --exclude 'state.json' --exclude 'tmp*/' $(SSH_HOST):$(REMOTE_DIR)/timelapse/ timelapse/

timelapse: fetch-images
	pipenv run python3 scripts/make_timelapse.py \
		--input-dir $(LOCAL_IMG_DIR) \
		--output $(TIMELAPSE_OUT) \
		--scale $(TIMELAPSE_SCALE) \
		--min-duration $(TIMELAPSE_MIN_DURATION) \
		--max-duration $(TIMELAPSE_MAX_DURATION) \
		--fps $(TIMELAPSE_FPS) \
		--crf $(TIMELAPSE_CRF) \
		--codec $(TIMELAPSE_CODEC) \
		$(TIMELAPSE_ARGS)
