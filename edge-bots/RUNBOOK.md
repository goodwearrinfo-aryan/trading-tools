# Edge-Bots Runbook

## Quick Reference

### Service URLs
| Service | URL |
|---------|-----|
| Dashboard | https://edge-bots.example.com |
| Grafana | https://grafana.edge-bots.example.com |
| Prometheus | https://prometheus.edge-bots.example.com |
| Alertmanager | https://alertmanager.edge-bots.example.com |
| Vault | https://vault.edge-bots.example.com |

### Common Commands

```bash
# Check deployment status
kubectl get pods -n edge-bots -l app=edge-bots

# View logs
kubectl logs -n edge-bots -l app=edge-bots,component=app -f

# Port-forward for local access
kubectl port-forward -n edge-bots svc/edge-bots-app 8081:8081

# Check health
curl https://edge-bots.example.com/api/health

# View metrics
curl https://edge-bots.example.com/metrics
```

---

## Common Operations

### Deploy New Version
```bash
# Update image tag
cd k8s/overlays/prod
kustomize edit set image ghcr.io/aryanagarwal/edge-bots=v1.2.3
kubectl apply -k .

# Or use the deploy script
./scripts/deploy.sh prod v1.2.3
```

### Rollback
```bash
# Quick rollback
kubectl rollout undo deployment/edge-bots-app -n edge-bots

# Rollback to specific revision
kubectl rollout undo deployment/edge-bots-app -n edge-bots --to-revision=5
```

### Scale
```bash
# Manual scale
kubectl scale deployment edge-bots-app -n edge-bots --replicas=5

# Check HPA status
kubectl get hpa -n edge-bots
```

---

## Alert Response Procedures

### Critical Alerts (Page Immediately)

#### ExecutionEngineDrawdownHalt
**Meaning:** Daily drawdown limit exceeded, trading halted
**Action:**
1. Check `/api/execution/health` for drawdown %
2. Review recent trades: `kubectl logs -n edge-bots -l app=edge-bots | grep -i pnl`
3. Verify positions: `kubectl exec -n edge-bots deploy/edge-bots-app -- python -c "from execution_engine import ExecutionEngine; e=ExecutionEngine(); print(e.get_pnl_attribution())"`
3. If false positive: `curl -X POST /api/execution/recovery`
3. If real: Review risk limits, consider reducing position sizes

#### HighConsecutiveFailures
**Meaning:** 3+ consecutive trade failures
**Action:**
1. Check recent errors: `kubectl logs -n edge-bots -l app=edge-bots | grep -i error | tail -20`
2. Check exchange connectivity: `kubectl exec -n edge-bots deploy/edge-bots-app -- python -c "from execution_engine import ExecutionEngine; e=ExecutionEngine(); print([e.get_health()])"`
3. Check exchange API status pages
4. If exchange issue: `curl -X POST /api/execution/halt` to pause trading

#### VaultSealed
**Meaning:** Vault is sealed, secrets inaccessible
**Action:**
1. Check Vault status: `curl https://vault.edge-bots.example.com/v1/sys/seal-status`
2. Unseal: `vault operator unseal <key1> <key2> <key3>`
3. Verify: `curl https://vault.edge-bots.example.com/v1/sys/health`

### Warning Alerts (Investigate Within 30min)

#### HighErrorRate
**Meaning:** >5% error rate on API requests
**Action:**
1. Check recent errors in logs
2. Check downstream dependencies (exchanges, databases)
3. Check if circuit breakers triggered

#### HighDrawdown
**Meaning:** Daily PnL drawdown > 10%
**Action:**
1. Review recent trades for large losses
2. Check if stop-losses working
2. Consider manual halt: `curl -X POST /api/execution/halt`

#### MLModelDriftDetected
**Meaning:** Model predictions drifting from training distribution
**Action:**
1. Check `/api/execution/ml/status` for drift details
2. Trigger retrain: `curl -X POST /api/execution/retrain`
2. Review recent model performance in Grafana

#### HighMemory/CPU
**Action:**
1. Check for memory leaks: `kubectl top pods -n edge-bots`
2. Check for memory leaks in application logs
3. Consider scaling: `kubectl scale deployment edge-bots-app -n edge-bots --replicas=5`

### Info Alerts (Monitor)

#### NoOpenPositions
**Meaning:** No open positions for 1+ hour
**Action:**
1. Check if markets are closed
2. Check if signals are being generated: `kubectl logs -n edge-bots | grep -i signal`
2. Check if engine is halted: `curl /api/execution/health | jq .health.status`

---

## Recovery Procedures

### Full System Recovery
1. Stop trading: `curl -X POST https://edge-bots.example.com/api/execution/halt`
2. Verify all positions closed: `curl https://edge-bots.example.com/api/execution/positions`
3. Restore from backup if needed
4. Restart: `kubectl rollout restart deployment/edge-bots-app -n edge-bots`

### Database Recovery
```bash
# Backup
kubectl exec -n edge-bots postgres-0 -- pg_dump -U edge_bots edge_bots > backup.sql

# Restore
kubectl exec -i -n edge-bots postgres-0 -- psql -U edge_bots -d edge_bots < backup.sql
```

### Vault Recovery
```bash
# Check seal status
vault status

# Unseal (requires 3 of 5 keys)
vault operator unseal <key1>
vault operator unseal <key2>
vault operator unseal <key3>
```

### Certificate Renewal
```bash
# Check cert expiry
kubectl get cert -n edge-bots

# Force renewal
kubectl delete secret edge-bots-tls -n edge-bots
# cert-manager will regenerate
```

---

## Useful Queries

### Prometheus Queries
```promql
# PnL by channel
sum by (channel) (execution_engine_channel_pnl)

# Drawdown over time
execution_engine_drawdown_pct

# Open positions by channel
execution_engine_channel_positions

# Correlation between channels
execution_engine_channel_correlation

# Error rate
sum(rate(http_requests_total{job="edge-bots-app",code=~"5.."}[5m])) / sum(rate(http_requests_total{job="edge-bots-app"}[5m]))

# PnL by channel
sum by (channel) (execution_engine_channel_pnl)

# Drawdown
execution_engine_drawdown_pct

# Open positions
execution_engine_open_positions
```

### Grafana Dashboard Links
- Overview: `https://grafana.example.com/d/edge-bots-overview`
- Execution Engine: `https://grafana.example.com/d/edge-bots-execution`
- PnL Attribution: `https://grafana.example.com/d/edge-bots-pnl`
- ML Monitoring: `https://grafana.example.com/d/edge-bots-ml`

---

## Contact Information

| Role | Contact | Escalation |
|--------|---------|------------|
| On-call Engineer | #edge-bots-oncall | PagerDuty |
| ML Engineer | #ml-oncall | PagerDuty |
| Platform Engineer | #platform-oncall | PagerDuty |
| Database Admin | #db-oncall | PagerDuty |

---

## Version History
| Version | Date | Changes |
|---------|------|---------|
| 1.0.0 | 2026-08-25 | Initial production release |