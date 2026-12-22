.PHONY: help check render up down reset status test lint clean

PYTHON ?= python3
PYTEST ?= pytest
PROFILE ?= lightweight
BOOT_MODE ?= uefi
NETWORK_MODE ?= isolated
SUSHY_BIND ?= 192.0.2.1
OUTPUT_DIR ?= generated

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

check: ## Verify host prerequisites (QEMU/KVM, libvirt, OVMF, sushy-tools/podman, Python)
	@PYTHON_BIN="$(PYTHON)" ./scripts/check-prereqs.sh

render: ## Render libvirt XML, sushy-tools config, and OpenShift/ocp-metal-ui inventory
	@$(PYTHON) ./scripts/render-lab.py \
		--config config/nodes.yml \
		--output-dir "$(OUTPUT_DIR)" \
		--profile "$(PROFILE)" \
		--boot-mode "$(BOOT_MODE)" \
		--network-mode "$(NETWORK_MODE)" \
		--sushy-bind "$(SUSHY_BIND)"

up: ## Bring up isolated PXE network, 3 virtual bare-metal nodes, and sushy-tools BMC
	@PYTHON_BIN="$(PYTHON)" ./scripts/lab-up.sh \
		--profile "$(PROFILE)" \
		--boot-mode "$(BOOT_MODE)" \
		--network-mode "$(NETWORK_MODE)" \
		--sushy-bind "$(SUSHY_BIND)" \
		--output-dir "$(OUTPUT_DIR)"

down: ## Stop and undefine virtual nodes and sushy-tools (add PURGE=1 to delete disks & network)
	@PYTHON_BIN="$(PYTHON)" ./scripts/lab-down.sh $(if $(filter 1 true yes,$(PURGE)),--purge,)

reset: ## Wipe node disks + UEFI NVRAM and reset all nodes to PXE-ready state
	@PYTHON_BIN="$(PYTHON)" ./scripts/lab-reset.sh \
		--profile "$(PROFILE)" \
		--boot-mode "$(BOOT_MODE)" \
		--output-dir "$(OUTPUT_DIR)"

status: ## Show libvirt network, VM states, disk status, and Redfish BMC reachability
	@PYTHON_BIN="$(PYTHON)" ./scripts/lab-status.sh

test: ## Run automated pytest validation suite
	@$(PYTEST) -v tests/

lint: ## Run bash syntax check, shellcheck, and gitleaks secret scan
	@for f in scripts/*.sh sushy/*.sh; do bash -n "$$f"; done
	@shellcheck scripts/*.sh sushy/*.sh
	@gitleaks detect --no-git --redact --source .

clean: ## Remove rendered output directory
	@rm -rf "$(OUTPUT_DIR)"
