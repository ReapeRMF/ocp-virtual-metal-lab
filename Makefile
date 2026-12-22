.PHONY: help check render up down reset status test lint clean

PYTHON ?= python3
PYTEST ?= pytest
PROFILE ?= lightweight
BOOT_MODE ?= uefi
OUTPUT_DIR ?= generated
CONFIG ?= config/nodes.yml

# NETWORK_MODE and SUSHY_BIND are only forwarded when set on the command line
# (e.g. make up NETWORK_MODE=nat). Otherwise render uses config/nodes.yml, and
# reset/status reuse the values recorded by the last render.
NET_ARG = $(if $(filter command line,$(origin NETWORK_MODE)),--network-mode "$(NETWORK_MODE)",)
BIND_ARG = $(if $(filter command line,$(origin SUSHY_BIND)),--sushy-bind "$(SUSHY_BIND)",)
BOOT_ARG = $(if $(filter command line,$(origin BOOT_MODE)),--boot-mode "$(BOOT_MODE)",)

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

check: ## Verify host prerequisites (QEMU/KVM, libvirt, OVMF, sushy-tools/podman, Python)
	@PYTHON_BIN="$(PYTHON)" ./scripts/check-prereqs.sh

render: ## Render libvirt XML, sushy-tools config, and OpenShift/ocp-metal-ui inventory
	@$(PYTHON) ./scripts/render-lab.py \
		--config "$(CONFIG)" \
		--output-dir "$(OUTPUT_DIR)" \
		--profile "$(PROFILE)" \
		--boot-mode "$(BOOT_MODE)" \
		$(NET_ARG) $(BIND_ARG)

up: ## Bring up isolated PXE network, virtual bare-metal nodes, and sushy-tools BMC
	@PYTHON_BIN="$(PYTHON)" ./scripts/lab-up.sh \
		--config "$(CONFIG)" \
		--profile "$(PROFILE)" \
		$(BOOT_ARG) \
		$(NET_ARG) $(BIND_ARG) \
		--output-dir "$(OUTPUT_DIR)"

down: ## Stop and undefine lab nodes and this lab's sushy-tools (PURGE=1 also deletes disks, NVRAM & network)
	@PYTHON_BIN="$(PYTHON)" ./scripts/lab-down.sh --config "$(CONFIG)" --output-dir "$(OUTPUT_DIR)" \
		$(if $(filter 1 true yes,$(PURGE)),--purge,)

reset: ## Wipe node disks + UEFI NVRAM and reset all nodes to PXE-ready state
	@PYTHON_BIN="$(PYTHON)" ./scripts/lab-reset.sh \
		--config "$(CONFIG)" \
		$(BOOT_ARG) \
		$(if $(filter command line,$(origin PROFILE)),--profile "$(PROFILE)",) \
		$(NET_ARG) $(BIND_ARG) \
		--output-dir "$(OUTPUT_DIR)"

status: ## Show libvirt network, VM states, disk status, and Redfish BMC reachability
	@PYTHON_BIN="$(PYTHON)" ./scripts/lab-status.sh --config "$(CONFIG)" --output-dir "$(OUTPUT_DIR)"

test: ## Run automated pytest validation suite
	@$(PYTEST) -v -p no:cacheprovider tests/

lint: ## Run bash syntax check, shellcheck, and gitleaks secret scan
	@for f in scripts/*.sh sushy/*.sh; do bash -n "$$f"; done
	@shellcheck -x scripts/*.sh sushy/*.sh
	@gitleaks detect --no-git --redact --source .

clean: ## Remove rendered output directory
	@rm -rf "$(OUTPUT_DIR)"
