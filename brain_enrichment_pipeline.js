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
// PHASE 1: FIND (100 agents in parallel)
// ───────────────────────────────────────────────────────────────────────────

phase('Find')

log(`Deploying 100 finder agents across ${FINDER_SPECS.length} specializations...`)

const findings = await parallel(FINDER_SPECS.map(spec => () =>
  agent(
    `Find novel Polymarket edges in the "${spec.topic}" domain. Focus: ${spec.focus}.
     Search keyless sources (news, Reddit, on-chain, technical signals, whale behavior).
     Return: [{title, signal, confidence (0-1), source, timestamp}]
     Only return signals that could be NEW edges (not already priced in liquid markets).`,
    {
      label: `find:${spec.id}`,
      phase: 'Find',
      schema: {
        type: 'object',
        properties: {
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
  ).then(r => ({ spec: spec.id, signals: r?.signals || [] }))
))

const allFindings = findings.filter(Boolean).flatMap(f =>
  f.signals.map(s => ({ ...s, finder: f.spec }))
)

log(`Found ${allFindings.length} total signals across ${FINDER_SPECS.length} finders`)

// ───────────────────────────────────────────────────────────────────────────
// PHASE 2: DECIDE (Multi-lens voting)
// ───────────────────────────────────────────────────────────────────────────

phase('Decide')

const DECISION_LENSES = [
  { name: 'novelty', prompt: 'Is this NOVEL (not already in BRAIN or priced in existing book)?' },
  { name: 'quality', prompt: 'Is this a REAL signal or noise/survivorship bias?' },
  { name: 'impact', prompt: 'What is the $ impact if this is true?' },
  { name: 'buildable', prompt: 'Can the paper bot actually build and trade this?' },
  { name: 'risk', prompt: 'What is the tail risk if we get this wrong?' }
]

log(`Running ${DECISION_LENSES.length}-lens vote on ${allFindings.length} findings...`)

const decisions = await pipeline(
  allFindings,
  finding =>
    parallel(DECISION_LENSES.map(lens => () =>
      agent(
        `Judge this Polymarket finding on the "${lens.name}" lens: ${lens.prompt}
         Finding: "${finding.title}" - ${finding.signal}
         Confidence: ${finding.confidence}
         Source: ${finding.source}

         Return: {vote: 'YES'|'MAYBE'|'NO', reasoning: string, score: 0-1}`,
        {
          label: `judge:${lens.name}`,
          phase: 'Decide',
          schema: {
            type: 'object',
            properties: {
              vote: { type: 'string', enum: ['YES', 'MAYBE', 'NO'] },
              reasoning: { type: 'string' },
              score: { type: 'number' }
            }
          }
        }
      ).then(v => ({ lens: lens.name, ...v }))
    ))
    .then(votes => ({ finding, votes: votes.filter(Boolean) }))
)

const survived = decisions.filter(d => {
  const yesVotes = d.votes.filter(v => v.vote === 'YES').length
  const noVotes = d.votes.filter(v => v.vote === 'NO').length
  const avgScore = d.votes.reduce((sum, v) => sum + v.score, 0) / d.votes.length
  return yesVotes >= 2 && noVotes <= 1 && avgScore >= 0.5
})

log(`${survived.length}/${allFindings.length} findings passed multi-lens gate (≥2 YES, ≤1 NO, avg score ≥0.5)`)

// ───────────────────────────────────────────────────────────────────────────
// PHASE 3: ADD (Graphify to BRAIN)
// ───────────────────────────────────────────────────────────────────────────

phase('Add')

log(`Adding ${survived.length} approved findings to BRAIN vault via graphify...`)

if (survived.length > 0) {
  const addResults = await parallel(survived.slice(0, 20).map((d, idx) => () =>
    agent(
      `Graphify this Polymarket edge finding into Obsidian vault nodes:
       Title: "${d.finding.title}"
       Signal: ${d.finding.signal}
       Finder: ${d.finding.finder}
       Source: ${d.finding.source}
       Votes: ${JSON.stringify(d.votes)}

       Create:
       1. Main concept node with title, description, type (edge/mechanism/lesson)
       2. Finder concept linked to source
       3. Confidence score and vote breakdown
       4. Wikilinks to related BRAIN concepts (if any match)
       5. Return markdown for vault: {title, path, content, wikilinks}`,
      {
        label: `add:graphify-${idx}`,
        phase: 'Add'
      }
    ).then(r => ({
      finding: d.finding.title,
      graphified: true,
      result: r
    }))
  ))

  log(`Graphified ${addResults.filter(r => r?.graphified).length} findings to vault`)

  return {
    summary: {
      finders_deployed: FINDER_SPECS.length,
      signals_found: allFindings.length,
      passed_decide_gate: survived.length,
      added_to_brain: addResults.filter(r => r?.graphified).length,
      survival_rate: `${Math.round(100 * survived.length / allFindings.length)}%`
    },
    findings: survived.map(d => ({
      title: d.finding.title,
      finder: d.finding.finder,
      votes: d.votes,
      confidence: d.finding.confidence
    }))
  }
} else {
  log('No findings passed the multi-lens gate')
  return {
    summary: {
      finders_deployed: FINDER_SPECS.length,
      signals_found: allFindings.length,
      passed_decide_gate: 0,
      added_to_brain: 0,
      survival_rate: '0%'
    }
  }
}
