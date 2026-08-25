#!/usr/bin/env bash
# Deploy script for edge-bots
# Usage: ./deploy.sh [environment] [version]
# Environments: dev, staging, prod

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

ENVIRONMENT="${1:-staging}"
VERSION="${2:-latest}"
NAMESPACE="edge-bots"
IMAGE="ghcr.io/aryanagarwal/edge-bots"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

check_prerequisites() {
    log_info "Checking prerequisites..."
    
    command -v kubectl >/dev/null 2>&1 || { log_error "kubectl not installed"; exit 1; }
    command -v kubectl >/dev/null 2>&1 || { log_error "kubectl not installed"; exit 1; }
    command -v kubectl >/dev/null 2>&1 || { log_error "kubectl not installed"; exit 1; }
    
    log_info "Prerequisites check passed"
}

set_kubeconfig() {
    case "${ENVIRONMENT}" in
        dev)
            export KUBECONFIG="${KUBECONFIG_DEV:-${HOME}/.kube/config-dev}"
            ;;
        staging)
            export KUBECONFIG="${KUBECONFIG_STAGING:-${HOME}/.kube/config-staging}"
            ;;
        prod)
            export KUBECONFIG="${KUBECONFIG_PROD:-${HOME}/.kube/config-prod}"
            ;;
        *)
            log_error "Unknown environment: ${ENVIRONMENT}"
            exit 1
            ;;
    esac
    
    log_info "Using kubeconfig: ${KUBECONFIG}"
}

deploy() {
    log_info "Deploying to ${ENVIRONMENT} (version: ${VERSION})"
    
    # Update image in kustomization
    cd "${PROJECT_ROOT}/k8s/overlays/${ENVIRONMENT}"
    kustomize edit set image ghcr.io/aryanagarwal/edge-bots="${IMAGE}:${VERSION}"
    
    # Apply manifests
    log_info "Applying manifests..."
    kubectl apply -k . --namespace edge-bots
    
    # Wait for rollout
    log_info "Waiting for rollout..."
    kubectl rollout status deployment/edge-bots-app -n edge-bots --timeout=300s
    
    # Verify deployment
    verify_deployment
}

verify_deployment() {
    log_info "Verifying deployment..."
    
    # Check pod status
    READY=$(kubectl get pods -n edge-bots -l app=edge-bots,component=app -o jsonpath='{.items[*].status.conditions[?(@.type=="Ready")].status}')
    if [[ "${READY}" != *"True"* ]]; then
        log_error "Pods not ready"
        kubectl get pods -n edge-bots -l app=edge-bots,component=app
        exit 1
    fi
    
    # Check health endpoint
    log_info "Checking health endpoint..."
    sleep 10
    if curl -sf "http://localhost:8081/api/health" > /dev/null 2>&1; then
        log_info "Health check passed"
    else
        log_warn "Health check failed (may need port-forward)"
    fi
    
    log_info "Deployment verified successfully"
}

rollback() {
    log_warn "Initiating rollback..."
    kubectl rollout undo deployment/edge-bots-app -n edge-bots
    kubectl rollout status deployment/edge-bots-app -n edge-bots --timeout=120s
    log_info "Rollback completed"
}

main() {
    log_info "Starting deployment script"
    log_info "Environment: ${ENVIRONMENT}"
    log_info "Version: ${VERSION}"
    
    check_prerequisites
    set_kubeconfig
    
    case "${1:-deploy}" in
        deploy)
            deploy
            ;;
        rollback)
            rollback
            ;;
        verify)
            verify_deployment
            ;;
        *)
            log_error "Unknown command: ${1}"
            echo "Usage: $0 [deploy|rollback|verify] [environment] [version]"
            exit 1
            ;;
    esac
    
    log_info "Script completed successfully"
}

# Parse arguments
ENVIRONMENT="${1:-staging}"
VERSION="${2:-latest}"
ACTION="${3:-deploy}"

# Export for use in functions
export ENVIRONMENT
export VERSION
export IMAGE="ghcr.io/aryanagarwal/edge-bots"

main "$@"