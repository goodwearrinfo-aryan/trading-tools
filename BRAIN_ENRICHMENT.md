# Brain Enrichment Pipeline

**Mission:** Continuously feed novel Polymarket edges into the BRAIN knowledge graph via a 100-finder sweep → multi-lens decide → graphify add workflow.

---

## Architecture

### Phase 1: FIND (100 Agents in Parallel)

**100 specialized finder agents** across 5 dimensions:

- **15 Market Categories**: Tech, Geo, Crypto, Sports, Weather, Elections, Macro, M&A, Bankruptcy, Litigation, Entertainment, Science, Health, Energy, Commodities
- **20 Signal Types**: Whale behavior (5), On-chain (5), News/catalyst (5), Technical (5)
- **20 Detection Methods**: Resolution misread (5), Arbitrage (5), Correlation (5), Timing anomalies (5)
- **20 Data Sources**: Twitter (5), Reddit (5), News APIs (5), Blockchain (5)
- **15 Time Horizons**: Intraday (3), Day-trade (3), Swing (3), Trend (3), Structural (3)
- **10 Confidence/Risk Profiles**: High-conv/low-risk, high-conv/high-risk, low-conv/low-risk, low-conv/high-risk, unknown/anomaly (2 each)

**Execution:**
```bash
python3 brain_enrichment_run.py
```

Each finder searches keyless sources (news, Reddit, on-chain, technical signals, whale behavior) and returns confidence-scored signals.

### Phase 2: DECIDE (5 Judgment Lenses)

Multi-lens voting on each finding:

1. **Novelty**: Is this already in BRAIN or priced in existing book?
2. **Quality**: Real signal or noise/survivorship bias?
3. **Impact**: $ value if true?
4. **Buildability**: Can the bot trade this?
5. **Risk**: Tail blow-up risk?

**Gate**: Finding survives if ≥2/3 votes YES + avg score ≥0.5

### Phase 3: ADD (Graphify to BRAIN)

Approved findings are graphified into Obsidian vault:
- Main concept node (title, type, description)
- Source/finder linkage
- Wikilinks to related BRAIN concepts
- Confidence scores + vote breakdown
- Auto-commit to git

---

## Configuration

**File**: `brain_enrichment_config.json`

```json
{
  "phases": {
    "find": {
      "agents": 100,
      "parallelism": 10,
      "data_sources": ["twitter", "reddit", "news_api", "blockchain", "market_data", "whale_tracking", "technical_signals"]
    },
    "decide": {
      "min_yes_votes": 2,
      "max_no_votes": 1,
      "min_avg_score": 0.5
    },
    "add": {
      "max_findings_per_run": 20,
      "vault_path": "~/Documents/PolymarketVault/Brain/",
      "git_commit": true
    }
  },
  "filters": {
    "deduplicate_against_brain": true,
    "exclude_graveyard_patterns": true,
    "require_source": true
  }
}
```

---

## Usage

### Manual Run
```bash
python3 brain_enrichment_run.py
```

### Scheduled (Daily)
```bash
launchctl list | grep brain-enrichment  # verify running
tail -f /tmp/brain-enrichment.log       # watch logs
```

### View Results
```bash
# Check Obsidian vault for new Brain/* notes
open ~/Documents/PolymarketVault/Brain.md

# Check git history
cd ~/Documents/edge-bots
git log --oneline | grep "brain-enrichment"
```

---

## Agents Used

**Finders**: Custom prompts (100 configurations of core search template)

**Deciders**: 
- free-judge-groq, free-judge-cerebras, free-judge-sambanova (multi-lens votes)
- nv-judge (NVIDIA Maverick for cost-free ranking)

**Adders**:
- graphify-scribe (extract concepts, create vault notes)
- brain-gatekeeper (integration check)
- free-data-cartographer (world data linking)

---

## Performance & Costs

- **Find phase**: ~5-10 min (100 agents, ~10 parallel)
- **Decide phase**: ~10-15 min (5 lenses per finding)
- **Add phase**: ~5 min (graphify max 20/run)

**Cost**: $0 metered (free LLM chain only: Groq, Cerebras, SambaNova, NVIDIA)

---

## Monitoring

**State File**: `brain_enrichment_state.json`
- Tracks run history, findings added, deduplication cache

**Logs**: `/tmp/brain-enrichment.log` (stdout), `/tmp/brain-enrichment.err.log` (errors)

---

## Known Limitations

1. **100 finders run sequentially through phases** (not optimal for speed; parallelism within decision phase is the bottleneck)
2. **Max 20 findings per run** added to vault (avoid vault churn)
3. **Deduplication** only against current BRAIN (not graveyard history)
4. **No real-time updates** (scheduled daily; see config for schedule change)

---

## Next Steps

1. **Tune finder prompts**: Tweak topic focus for each of the 100 to reduce noise
2. **Add confidence thresholds**: Adjust min_avg_score or survival gate in config
3. **Expand add phase**: Increase max_findings_per_run after vault stabilizes
4. **Cross-link System Map**: Link Brain concepts to relevant agents/skills in the System Map

---

**Created**: 2026-07-24  
**Version**: 1.0.0  
**Status**: Live (launchd job running daily)
