import { Movers, type Coin } from "crypto-terminal-ui";

const icon = (color: string) =>
  "data:image/svg+xml," +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><circle cx="8" cy="8" r="8" fill="${color}"/></svg>`
  );

const spark = (start: number, drift: number) =>
  Array.from({ length: 24 }, (_, i) => start + drift * i + Math.sin(i * 1.7) * start * 0.01);

const base = {
  change1h: 0.1,
  change7d: 3.2,
  high24h: null,
  low24h: null,
};

const gainers: Coin[] = [
  { ...base, id: "dogecoin", symbol: "DOGE", name: "Dogecoin", image: icon("#c2a633"), price: 0.3182, change24h: 12.74, marketCap: 4.7e10, volume24h: 2.8e9, rank: 5, sparkline: spark(0.27, 0.002) },
  { ...base, id: "pepe", symbol: "PEPE", name: "Pepe", image: icon("#3d8130"), price: 0.0000189, change24h: 9.41, marketCap: 7.9e9, volume24h: 1.6e9, rank: 24, sparkline: spark(0.000017, 0.00000008) },
  { ...base, id: "solana", symbol: "SOL", name: "Solana", image: icon("#14f195"), price: 218.6, change24h: 6.31, marketCap: 1.04e11, volume24h: 6.4e9, rank: 3, sparkline: spark(202, 0.7) },
  { ...base, id: "sui", symbol: "SUI", name: "Sui", image: icon("#4da2ff"), price: 4.86, change24h: 5.12, marketCap: 1.4e10, volume24h: 1.2e9, rank: 14, sparkline: spark(4.6, 0.011) },
  { ...base, id: "chainlink", symbol: "LINK", name: "Chainlink", image: icon("#2a5ada"), price: 21.84, change24h: 3.97, marketCap: 1.4e10, volume24h: 8.9e8, rank: 12, sparkline: spark(20.8, 0.045) },
  { ...base, id: "bitcoin", symbol: "BTC", name: "Bitcoin", image: icon("#f7931a"), price: 104250.32, change24h: 2.84, marketCap: 2.06e12, volume24h: 4.81e10, rank: 1, sparkline: spark(100800, 150) },
];

const losers: Coin[] = [
  { ...base, id: "worldcoin", symbol: "WLD", name: "Worldcoin", image: icon("#6b7280"), price: 1.94, change24h: -8.63, change1h: -0.4, change7d: -12.1, marketCap: 3.4e9, volume24h: 4.1e8, rank: 38, sparkline: spark(2.18, -0.01) },
  { ...base, id: "aptos", symbol: "APT", name: "Aptos", image: icon("#0fa3a3"), price: 8.12, change24h: -6.27, change1h: -0.2, change7d: -9.4, marketCap: 4.9e9, volume24h: 3.6e8, rank: 29, sparkline: spark(8.8, -0.03) },
  { ...base, id: "arbitrum", symbol: "ARB", name: "Arbitrum", image: icon("#28a0f0"), price: 0.71, change24h: -4.85, change1h: -0.1, change7d: -7.2, marketCap: 3.1e9, volume24h: 2.9e8, rank: 41, sparkline: spark(0.76, -0.002) },
  { ...base, id: "ripple", symbol: "XRP", name: "XRP", image: icon("#23292f"), price: 2.41, change24h: -3.62, change1h: -0.08, change7d: -3.9, marketCap: 1.38e11, volume24h: 3.9e9, rank: 4, sparkline: spark(2.55, -0.006) },
  { ...base, id: "cardano", symbol: "ADA", name: "Cardano", image: icon("#0033ad"), price: 0.92, change24h: -2.45, change1h: -0.31, change7d: -5.1, marketCap: 3.3e10, volume24h: 1.1e9, rank: 9, sparkline: spark(0.97, -0.002) },
  { ...base, id: "polkadot", symbol: "DOT", name: "Polkadot", image: icon("#e6007a"), price: 6.34, change24h: -1.18, change1h: -0.05, change7d: -2.6, marketCap: 9.6e9, volume24h: 5.2e8, rank: 18, sparkline: spark(6.5, -0.007) },
];

export const Default = () => (
  <div style={{ height: 280, background: "#0a0c0f" }}>
    <Movers gainers={gainers} losers={losers} onSelect={() => {}} />
  </div>
);

export const TopThree = () => (
  <div style={{ height: 160, background: "#0a0c0f" }}>
    <Movers gainers={gainers.slice(0, 3)} losers={losers.slice(0, 3)} onSelect={() => {}} />
  </div>
);
