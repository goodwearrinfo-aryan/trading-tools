import { MarketTable, type Coin } from "crypto-terminal-ui";

const icon = (color: string) =>
  "data:image/svg+xml," +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><circle cx="8" cy="8" r="8" fill="${color}"/></svg>`
  );

const spark = (start: number, drift: number) =>
  Array.from({ length: 24 }, (_, i) => start + drift * i + Math.sin(i * 1.7) * start * 0.01);

const coins: Coin[] = [
  { id: "bitcoin", symbol: "BTC", name: "Bitcoin", image: icon("#f7931a"), price: 104250.32, change1h: 0.21, change24h: 2.84, change7d: 6.12, marketCap: 2.06e12, volume24h: 4.81e10, high24h: 105100, low24h: 101200, rank: 1, sparkline: spark(98000, 280) },
  { id: "ethereum", symbol: "ETH", name: "Ethereum", image: icon("#627eea"), price: 3890.14, change1h: -0.12, change24h: 1.93, change7d: 4.7, marketCap: 4.68e11, volume24h: 2.21e10, high24h: 3940, low24h: 3790, rank: 2, sparkline: spark(3700, 9) },
  { id: "solana", symbol: "SOL", name: "Solana", image: icon("#14f195"), price: 218.6, change1h: 0.45, change24h: 5.31, change7d: 12.4, marketCap: 1.04e11, volume24h: 6.4e9, high24h: 222.4, low24h: 205.1, rank: 3, sparkline: spark(195, 1.1) },
  { id: "ripple", symbol: "XRP", name: "XRP", image: icon("#23292f"), price: 2.41, change1h: -0.08, change24h: -1.62, change7d: -3.9, marketCap: 1.38e11, volume24h: 3.9e9, high24h: 2.49, low24h: 2.37, rank: 4, sparkline: spark(2.55, -0.006) },
  { id: "dogecoin", symbol: "DOGE", name: "Dogecoin", image: icon("#c2a633"), price: 0.3182, change1h: 0.95, change24h: 8.74, change7d: 15.2, marketCap: 4.7e10, volume24h: 2.8e9, high24h: 0.325, low24h: 0.291, rank: 5, sparkline: spark(0.27, 0.002) },
  { id: "cardano", symbol: "ADA", name: "Cardano", image: icon("#0033ad"), price: 0.92, change1h: -0.31, change24h: -2.45, change7d: -5.1, marketCap: 3.3e10, volume24h: 1.1e9, high24h: 0.96, low24h: 0.9, rank: 6, sparkline: spark(0.99, -0.003) },
  { id: "chainlink", symbol: "LINK", name: "Chainlink", image: icon("#2a5ada"), price: 21.84, change1h: 0.12, change24h: 3.07, change7d: 7.8, marketCap: 1.4e10, volume24h: 8.9e8, high24h: 22.1, low24h: 20.9, rank: 7, sparkline: spark(20, 0.08) },
  { id: "avalanche", symbol: "AVAX", name: "Avalanche", image: icon("#e84142"), price: 38.45, change1h: null, change24h: -0.84, change7d: 2.3, marketCap: 1.6e10, volume24h: 7.2e8, high24h: 39.6, low24h: 37.8, rank: 8, sparkline: spark(37, 0.06) },
];

export const Default = () => (
  <div style={{ height: 320, background: "#0a0c0f" }}>
    <MarketTable coins={coins} selected="bitcoin" onSelect={() => {}} />
  </div>
);

export const TopMovers = () => (
  <div style={{ height: 200, background: "#0a0c0f" }}>
    <MarketTable
      coins={[...coins].sort((a, b) => (b.change24h ?? 0) - (a.change24h ?? 0)).slice(0, 4)}
      selected="dogecoin"
      onSelect={() => {}}
    />
  </div>
);
