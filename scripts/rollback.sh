#!/usr/bin/env bash
# Rollback script for edge-bots
# Usage: ./rollback.sh [environment] [revision]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

ENVIRONMENT="${1:-prod}"
REVISION="${2:-}"

NAMESPACE="edge-bots"
DEPLOYMENT="edge-bots-app"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_info() { echo -e "${GREEN}[INFO]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

check_prerequisites() {
    command -v kubectl >/dev/null 2>&1 || { echo "kubectl not installed"; exit 1; }
}

set_kubeconfig() {
    case "${ENVIRONMENT}" in
        dev) export KUBECONFIG="${KUBECONFIG_DEV:-${HOME}/.kube/config-dev}" ;;
        staging) export KUBECONFIG="${KUBECONFIG_STAGING:-${HOME}/.kube/config-staging}" ;;
        prod) export KUBECONFIG="${KUBECONFIG_PROD:-${HOME}/.kube/config-prod}" ;;
        *) echo "Unknown environment: ${ENVIRONMENT}"; exit 1 ;;
    esac
    echo "Using kubeconfig: ${KUBECONFIG}"
}

rollback() {
    local revision="${1:-}"
    
    echo "Rolling back ${DEPLOYMENT} in namespace ${NAMESPACE}"
    
    if [ -n "${REVISION}" ]; then
        echo "Rolling back to revision ${REVISION}"
        kubectl rollout undo deployment/${DEPLOYMENT} -n ${NAMESPACE} --to-revision=${REVISION}
    else
        echo "Rolling back to previous revision"
        kubectl rollout undo deployment/${DEPLOYMENT} -n ${NAMESPACE}
    fi
    
    echo "Waiting for rollout to complete..."
    kubectl rollout status deployment/${DEPLOYMENT} -n ${NAMESPACE} --timeout=120s
    
    # Verify rollback
    READY=$(kubectl get pods -n edge-bots -l app=edge-bots,component=app -o jsonpath='{.items[*].status.conditions[?(@.type=="Ready")].status}')
    if [[ "${READY}" != *"True"* ]]; then
        echo "ERROR: Pods not ready after rollback"
        kubectl get pods -n edge-bots -l app=edge-bots,component=app
        exit 1
    fi
    
    echo "Rollback completed successfully"
}

show_history() {
    echo "Deployment history:"
    kubectl rollout history deployment/${DEPLOYMENT} -n ${NAMESPACE}
}

main() {
    local ACTION="${1:-rollback}"
    
    case "${ACTION}" in
        rollback)
            check_prerequisites
            set_kubeconfig
            rollback "${2:-}"
            ;;
        history)
            check_prerequisites
            set_kubeconfig
            show_history
            ;;
        *)
            echo "Usage: $0 [rollback|history] [environment] [revision]"
            exit 1
            ;;
    esac
}

export ENVIRONMENT="${ENVIRONMENT:-prod}"
export REVISION="${REVISION:-}"

main "$@"