import { StatusBar, type GlobalStats } from "crypto-terminal-ui";

const bullGlobal: GlobalStats = {
  totalMarketCap: 3.42e12,
  totalVolume: 1.18e11,
  btcDominance: 60.2,
  ethDominance: 13.7,
  marketCapChange24h: 2.84,
  activeCryptos: 17243,
};

const bearGlobal: GlobalStats = {
  totalMarketCap: 2.91e12,
  totalVolume: 1.62e11,
  btcDominance: 63.8,
  ethDominance: 11.9,
  marketCapChange24h: -4.37,
  activeCryptos: 17198,
};

// The bar needs ~1200px; cfg.overrides.StatusBar.viewport = "1280x200" provides it.
const fit = { background: "#0a0c0f", minWidth: 1200 } as const;

export const LiveBull = () => (
  <div style={fit}>
    <StatusBar
      global={bullGlobal}
      fearGreed={{ value: 72, classification: "Greed" }}
      countdown={42}
      live={true}
      premium={{ onChain: true, social: true }}
    />
  </div>
);

export const StaleFear = () => (
  <div style={fit}>
    <StatusBar
      global={bearGlobal}
      fearGreed={{ value: 12, classification: "Extreme Fear" }}
      countdown={0}
      live={false}
    />
  </div>
);
