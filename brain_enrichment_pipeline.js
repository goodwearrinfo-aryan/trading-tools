export const meta = {
  name: 'brain-enrichment-pipeline',
  description: 'Parallel 100-finder sweep → multi-lens decide → BRAIN add pipeline',
  phases: [
    { title: 'Find', detail: '100 specialized finders across markets, signals, sources' },
    { title: 'Decide', detail: '30 judges vote on novelty, quality, impact' },
    { title: 'Add', detail: 'Graphify findings and add to BRAIN vault' }
  ]
}

// ───────────────────────────────────────────────────────────────────────────
// FINDER SPECIALIZATIONS (100 agents)
// ───────────────────────────────────────────────────────────────────────────

const FINDER_SPECS = [
  // Market Category Finders (15)
  { id: 'tech-finder', topic: 'tech predictions', focus: 'AI, software, semiconductors' },
  { id: 'geo-finder', topic: 'geopolitics', focus: 'conflicts, sanctions, elections' },
  { id: 'crypto-finder', topic: 'crypto', focus: 'protocol, tokenomics, ecosystem' },
  { id: 'sports-finder', topic: 'sports', focus: 'teams, players, upsets' },
  { id: 'weather-finder', topic: 'weather', focus: 'climate impact on markets' },
  { id: 'election-finder', topic: 'elections', focus: 'polls, candidates, outcomes' },
  { id: 'economics-finder', topic: 'macroeconomics', focus: 'rates, inflation, employment' },
  { id: 'ma-finder', topic: 'M&A', focus: 'acquisitions, mergers, deals' },
  { id: 'bankruptcy-finder', topic: 'bankruptcy', focus: 'insolvencies, restructuring' },
  { id: 'litigation-finder', topic: 'litigation', focus: 'lawsuits, regulatory, settlements' },
  { id: 'entertainment-finder', topic: 'entertainment', focus: 'movies, music, streaming' },
  { id: 'science-finder', topic: 'scientific breakthroughs', focus: 'research, patents, discoveries' },
  { id: 'health-finder', topic: 'healthcare', focus: 'pharma, biotech, FDA approvals' },
  { id: 'energy-finder', topic: 'energy', focus: 'oil, gas, renewables, supply' },
  { id: 'commodities-finder', topic: 'commodities', focus: 'metals, agriculture, supply chains' },

  // Signal Type Finders (20)
  { id: 'whale-entry', topic: 'whale behavior', focus: 'large wallet accumulation patterns' },
  { id: 'whale-exit', topic: 'whale behavior', focus: 'large wallet exit patterns' },
  { id: 'whale-sizing', topic: 'whale behavior', focus: 'position sizing clusters' },
  { id: 'whale-timing', topic: 'whale behavior', focus: 'entry/exit timing patterns' },
  { id: 'whale-coord', topic: 'whale behavior', focus: 'coordinated multi-wallet moves' },

  { id: 'onchain-transfer', topic: 'on-chain', focus: 'token transfers and flows' },
  { id: 'onchain-accum', topic: 'on-chain', focus: 'large accumulations' },
  { id: 'onchain-liquidation', topic: 'on-chain', focus: 'liquidation signals' },
  { id: 'onchain-anomaly', topic: 'on-chain', focus: 'unusual on-chain behavior' },
  { id: 'onchain-governance', topic: 'on-chain', focus: 'governance changes' },

  { id: 'news-breaking', topic: 'news/catalyst', focus: 'breaking news' },
  { id: 'news-scheduled', topic: 'news/catalyst', focus: 'scheduled announcements' },
  { id: 'news-sentiment', topic: 'news/catalyst', focus: 'sentiment drift' },
  { id: 'news-contradiction', topic: 'news/catalyst', focus: 'market vs narrative' },
  { id: 'news-resolution', topic: 'news/catalyst', focus: 'resolution drift' },

  { id: 'tech-momentum', topic: 'technical signals', focus: 'momentum indicators' },
  { id: 'tech-reversion', topic: 'technical signals', focus: 'mean reversion setups' },
  { id: 'tech-volatility', topic: 'technical signals', focus: 'vol regime changes' },
  { id: 'tech-correlation', topic: 'technical signals', focus: 'correlation breakdowns' },
  { id: 'tech-cycle', topic: 'technical signals', focus: 'cycle patterns' },

  // Detection Method Finders (20)
  { id: 'misread-criteria', topic: 'resolution misread', focus: 'criteria ambiguity' },
  { id: 'misread-edge-case', topic: 'resolution misread', focus: 'edge case scenarios' },
  { id: 'misread-exclusion', topic: 'resolution misread', focus: 'hidden exclusions' },
  { id: 'misread-timing', topic: 'resolution misread', focus: 'timing/cutoff issues' },
  { id: 'misread-precedent', topic: 'resolution misread', focus: 'precedent mismatches' },

  { id: 'arb-xvenue', topic: 'arbitrage', focus: 'cross-venue divergence' },
  { id: 'arb-xtime', topic: 'arbitrage', focus: 'cross-time (futures vs spot)' },
  { id: 'arb-basket', topic: 'arbitrage', focus: 'complete-set locks' },
  { id: 'arb-skew', topic: 'arbitrage', focus: 'implied vol skew' },
  { id: 'arb-basis', topic: 'arbitrage', focus: 'perp-spot basis' },

  { id: 'corr-hidden', topic: 'correlation', focus: 'hidden dependencies' },
  { id: 'corr-regime', topic: 'correlation', focus: 'regime change contagion' },
  { id: 'corr-flight', topic: 'correlation', focus: 'flight-to-safety rotations' },
  { id: 'corr-alpha', topic: 'correlation', focus: 'alpha rotation signals' },
  { id: 'corr-breakdown', topic: 'correlation', focus: 'correlation breakdowns' },

  { id: 'timing-calendar', topic: 'timing anomalies', focus: 'calendar effects' },
  { id: 'timing-seasonality', topic: 'timing anomalies', focus: 'seasonal patterns' },
  { id: 'timing-announcement', topic: 'timing anomalies', focus: 'announcement windows' },
  { id: 'timing-settlement', topic: 'timing anomalies', focus: 'settlement race effects' },
  { id: 'timing-liquidity', topic: 'timing anomalies', focus: 'liquidity event timing' },

  // Data Source Finders (20)
  { id: 'twitter-sentiment', topic: 'Twitter/X', focus: 'sentiment analysis' },
  { id: 'twitter-insider', topic: 'Twitter/X', focus: 'insider hints' },
  { id: 'twitter-coord', topic: 'Twitter/X', focus: 'coordinated narratives' },
  { id: 'twitter-accuracy', topic: 'Twitter/X', focus: 'prediction track record' },
  { id: 'twitter-narrative', topic: 'Twitter/X', focus: 'narrative shifts' },

  { id: 'reddit-sentiment', topic: 'Reddit', focus: 'retail consensus' },
  { id: 'reddit-hidden', topic: 'Reddit', focus: 'hidden consensus signals' },
  { id: 'reddit-contrarian', topic: 'Reddit', focus: 'contrarian signals' },
  { id: 'reddit-dd', topic: 'Reddit', focus: 'due diligence threads' },
  { id: 'reddit-early', topic: 'Reddit', focus: 'early adoption signals' },

  { id: 'news-reuters', topic: 'news API', focus: 'Reuters stories' },
  { id: 'news-bloomberg', topic: 'news API', focus: 'Bloomberg analysis' },
  { id: 'news-cnbc', topic: 'news API', focus: 'CNBC breaking' },
  { id: 'news-ft', topic: 'news API', focus: 'Financial Times depth' },
  { id: 'news-crypto', topic: 'news API', focus: 'Crypto news feeds' },

  { id: 'chain-etherscan', topic: 'blockchain', focus: 'Ethereum transfers' },
  { id: 'chain-solscan', topic: 'blockchain', focus: 'Solana activity' },
  { id: 'chain-mempool', topic: 'blockchain', focus: 'BTC mempool dynamics' },
  { id: 'chain-bridge', topic: 'blockchain', focus: 'cross-chain bridges' },
  { id: 'chain-mev', topic: 'blockchain', focus: 'MEV patterns' },

  // Time Horizon Finders (15)
  { id: 'intraday-1h', topic: 'intraday', focus: '1h timeframe' },
  { id: 'intraday-4h', topic: 'intraday', focus: '4h timeframe' },
  { id: 'intraday-8h', topic: 'intraday', focus: '8h timeframe' },

  { id: 'daytrade-edge', topic: 'day trading', focus: 'same-day reversions' },
  { id: 'daytrade-flow', topic: 'day trading', focus: 'intraday flow patterns' },
  { id: 'daytrade-gap', topic: 'day trading', focus: 'gap-and-fade signals' },

  { id: 'swing-weekly', topic: 'swing', focus: 'weekly trends' },
  { id: 'swing-biweekly', topic: 'swing', focus: 'bi-weekly patterns' },
  { id: 'swing-monthly', topic: 'swing', focus: 'monthly cycles' },

  { id: 'trend-quarterly', topic: 'trend', focus: 'quarterly regimes' },
  { id: 'trend-yearly', topic: 'trend', focus: 'annual cycles' },
  { id: 'trend-structural', topic: 'trend', focus: 'multi-year secular' },

  { id: 'struct-macro', topic: 'structural', focus: 'macro structural shifts' },
  { id: 'struct-tech', topic: 'structural', focus: 'tech platform shifts' },
  { id: 'struct-regulation', topic: 'structural', focus: 'regulatory regime change' },

  // Confidence/Risk Finders (10)
  { id: 'highconv-lowrisk', topic: 'signal quality', focus: 'high conviction, low risk' },
  { id: 'highconv-lowrisk2', topic: 'signal quality', focus: 'high conviction, low risk (alt)' },
  { id: 'highconv-highrisk', topic: 'signal quality', focus: 'high conviction, high risk (tail)' },
  { id: 'highconv-highrisk2', topic: 'signal quality', focus: 'high conviction, high risk (alt)' },
  { id: 'lowconv-lowrisk', topic: 'signal quality', focus: 'low conviction, low risk (exploration)' },
  { id: 'lowconv-lowrisk2', topic: 'signal quality', focus: 'low conviction, low risk (alt)' },
  { id: 'lowconv-highrisk', topic: 'signal quality', focus: 'low conviction, high risk (anomaly)' },
  { id: 'lowconv-highrisk2', topic: 'signal quality', focus: 'low conviction, high risk (alt)' },
  { id: 'unknown-anomaly', topic: 'signal quality', focus: 'unknown conviction, anomaly' },
  { id: 'unknown-anomaly2', topic: 'signal quality', focus: 'unknown conviction, anomaly (alt)' }
]

// ───────────────────────────────────────────────────────────────────────────
// PHASE 1: FIND (100 local ollama queries via bash agent, zero API cost)
// ───────────────────────────────────────────────────────────────────────────

phase('Find')

log(`Deploying 100 local ollama finders (bash agent orchestration)...`)

// Batch-execute 100 ollama queries via bash agent (parallel, local, free)
const findings = await agent(
  `Run 100 local ollama queries for Polymarket edge discovery in parallel.

   FINDER SPECS (run each via: echo "prompt" | ollama run llama2):
${FINDER_SPECS.map((spec, i) => `
   ${i+1}. ${spec.id} (${spec.topic}): Find novel edges focusing on ${spec.focus}.
      Prompt: "Find novel Polymarket edges in ${spec.topic}. Focus: ${spec.focus}. Return JSON: {signals: [{title, signal, confidence 0-1, source, timestamp}]}"
`).join('')}

   Execute in parallel (background): for each spec, run ollama with the prompt.
   Collect results into ONE consolidated JSON:
   {
     finders: [
       { spec_id: "...", signals: [...] },
       ...
     ]
   }

   Return ONLY valid JSON. If a finder times out or errors, return empty signals array for that spec.`,
  {
    label: 'find:batch-ollama',
    phase: 'Find',
    schema: {
      type: 'object',
      properties: {
        finders: {
          type: 'array',
          items: {
            type: 'object',
            properties: {
              spec_id: { type: 'string' },
              signals: {
                type: 'array',
                items: {
                  type: 'object',
                  properties: {
                    title: { type: 'string' },
                    signal: { type: 'string' },
                    confidence: { type: 'number' },
                    source: { type: 'string' },
                    timestamp: { type: 'string' }
                  }
                }
              }
            }
          }
        }
      }
    },
    agentType: 'nv-worker'  // NVIDIA free tier (llama-4-maverick, $0 metered)
  }
)

const allFindings = (findings?.finders || []).flatMap(f =>
  f.signals.map(s => ({ ...s, finder: f.spec_id }))
)

log(`Found ${allFindings.length} total signals across ${FINDER_SPECS.length} local finders`)

// ───────────────────────────────────────────────────────────────────────────
// PHASE 2: DECIDE (Multi-lens voting via local ollama, free)
// ───────────────────────────────────────────────────────────────────────────

phase('Decide')

const DECISION_LENSES = [
  { name: 'novelty', prompt: 'Is this NOVEL (not already in BRAIN or priced in existing book)?' },
  { name: 'quality', prompt: 'Is this a REAL signal or noise/survivorship bias?' },
  { name: 'impact', prompt: 'What is the $ impact if this is true?' },
  { name: 'buildable', prompt: 'Can the paper bot actually build and trade this?' },
  { name: 'risk', prompt: 'What is the tail risk if we get this wrong?' }
]

log(`Running ${DECISION_LENSES.length}-lens vote on ${allFindings.length} findings via local ollama...`)

// Batch vote: run ollama once per finding with all 5 lenses (consolidate queries)
const decisions = await agent(
  `Vote on ${allFindings.length} Polymarket findings using 5 decision lenses. Use local ollama.

   For EACH finding:
   Title: "..." | Signal: "..." | Confidence: ... | Source: "..."

   Run ONCE per finding (NOT 5x per finding — consolidate into one prompt):
   "Judge this finding on 5 lenses: novelty (NOVEL?), quality (REAL?), impact ($ if true?), buildable (paper bot can trade?), risk (tail risk?).
    Return JSON: {
      novelty: {vote: YES|MAYBE|NO, score: 0-1},
      quality: {vote: YES|MAYBE|NO, score: 0-1},
      impact: {vote: YES|MAYBE|NO, score: 0-1},
      buildable: {vote: YES|MAYBE|NO, score: 0-1},
      risk: {vote: YES|MAYBE|NO, score: 0-1}
    }"

   Consolidate results:
   {
     decisions: [
       {
         finding_title: "...",
         votes: {novelty: {...}, quality: {...}, ...}
       },
       ...
     ]
   }

   Findings:
${allFindings.slice(0, 20).map(f => `   - "${f.title}": ${f.signal} (confidence ${f.confidence}, source: ${f.source})`).join('\n')}`,
  {
    label: 'decide:batch-ollama',
    phase: 'Decide',
    schema: {
      type: 'object',
      properties: {
        decisions: {
          type: 'array',
          items: {
            type: 'object',
            properties: {
              finding_title: { type: 'string' },
              votes: {
                type: 'object',
                properties: {
                  novelty: { type: 'object', properties: { vote: { type: 'string' }, score: { type: 'number' } } },
                  quality: { type: 'object', properties: { vote: { type: 'string' }, score: { type: 'number' } } },
                  impact: { type: 'object', properties: { vote: { type: 'string' }, score: { type: 'number' } } },
                  buildable: { type: 'object', properties: { vote: { type: 'string' }, score: { type: 'number' } } },
                  risk: { type: 'object', properties: { vote: { type: 'string' }, score: { type: 'number' } } }
                }
              }
            }
          }
        }
      }
    },
    agentType: 'nv-worker'  // NVIDIA free tier (llama-4-maverick, $0 metered)
  }
)

// Parse votes and apply gate
const survived = (decisions?.decisions || []).filter(d => {
  const votes = d.votes
  const yesCount = Object.values(votes).filter(v => v.vote === 'YES').length
  const noCount = Object.values(votes).filter(v => v.vote === 'NO').length
  const avgScore = Object.values(votes).reduce((sum, v) => sum + (v.score || 0), 0) / 5
  return yesCount >= 2 && noCount <= 1 && avgScore >= 0.5
})

log(`${survived.length}/${(decisions?.decisions || []).length} findings passed multi-lens gate (≥2 YES, ≤1 NO, avg ≥0.5)`)

// ───────────────────────────────────────────────────────────────────────────
// PHASE 3: ADD (Graphify to BRAIN vault via Claude + Obsidian + GitHub sync)
// ───────────────────────────────────────────────────────────────────────────

phase('Add')

log(`Adding ${survived.length} approved findings to BRAIN vault via graphify + GitHub sync...`)

const timestamp = new Date().toISOString()

if (survived.length > 0) {
  // Batch-graphify top 20 findings to vault (Claude handles complex Obsidian wikilink logic)
  const addResults = await parallel(survived.slice(0, 20).map((d, idx) => () =>
    agent(
      `Convert this Polymarket edge finding into Obsidian vault markdown and return the content.

       FINDING:
       - Title: "${d.finding_title}"
       - Votes: ${JSON.stringify(d.votes)}

       CREATE:
       1. Main concept node: title, description, type (edge/signal/mechanism), metadata
       2. Wikilinks to related BRAIN concepts: Polymarket, edges, signals, ${d.votes.novelty.vote === 'YES' ? 'high-novelty' : 'signals'}
       3. Vote breakdown table (novelty, quality, impact, buildable, risk)
       4. Tags: #polymarket #edge #signal #${timestamp.split('-')[0]}

       RETURN: {
         title: "...",
         path: "Brain/Findings/[date]-title.md",
         content: "full markdown",
         wikilinks: ["concept1", "concept2"]
       }`,
      {
        label: `add:graphify-${idx}`,
        phase: 'Add'
        // Uses default Claude agent (NOT ollama-local) — graphify needs reasoning
      }
    )
    .then(r => {
      // After graphify, write to vault + git commit (graphify-scribe handles this)
      return agent(
        `Persist this finding to the Obsidian vault and auto-commit to GitHub.
         Title: "${r.title}"
         Path: "${r.path}"
         Content: ${r.content.substring(0, 200)}...
         Wikilinks: ${r.wikilinks.join(', ')}

         1. Write markdown to ~/Documents/PolymarketVault/${r.path}
         2. Create wikilinks in the BRAIN index
         3. Git add + commit with message: "brain: add finding - ${r.title}"
         4. Return: {persisted: true, path, commit_hash}`,
        {
          label: `add:persist-${idx}`,
          phase: 'Add'
        }
      )
      .then(persist => ({
        finding: d.finding_title,
        graphified: true,
        persisted: persist?.persisted,
        path: persist?.path
      }))
    })
  ))

  const persisted = addResults.filter(r => r?.persisted).length
  log(`Graphified + persisted ${persisted}/${survived.length} findings to BRAIN vault`)
  log(`Auto-committed ${persisted} findings to GitHub`)

  return {
    summary: {
      finders_deployed: FINDER_SPECS.length,
      signals_found: allFindings.length,
      passed_decide_gate: survived.length,
      added_to_brain: persisted,
      survival_rate: `${Math.round(100 * survived.length / allFindings.length)}%`,
      timestamp: timestamp,
      vault_sync: 'obsidian',
      git_sync: 'github-committed'
    },
    findings: survived.slice(0, 20).map((d, i) => ({
      title: d.finding_title,
      votes: d.votes,
      persisted: addResults[i]?.persisted
    }))
  }
} else {
  log('No findings passed the multi-lens gate — skipping Add phase')
  return {
    summary: {
      finders_deployed: FINDER_SPECS.length,
      signals_found: allFindings.length,
      passed_decide_gate: 0,
      added_to_brain: 0,
      survival_rate: '0%',
      timestamp: timestamp
    }
  }
}
