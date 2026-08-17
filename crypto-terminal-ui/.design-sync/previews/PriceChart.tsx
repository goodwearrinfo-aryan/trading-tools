import { PriceChart, type Coin } from "crypto-terminal-ui";

const icon = (color: string) =>
  "data:image/svg+xml," +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><circle cx="8" cy="8" r="8" fill="${color}"/></svg>`
  );

const spark = (start: number, drift: number) =>
  Array.from({ length: 24 }, (_, i) => start + drift * i + Math.sin(i * 1.7) * start * 0.01);

const btc: Coin = {
  id: "bitcoin",
  symbol: "BTC",
  name: "Bitcoin",
  image: icon("#f7931a"),
  price: 104250.32,
  change1h: 0.21,
  change24h: 2.84,
  change7d: 6.12,
  marketCap: 2.06e12,
  volume24h: 4.81e10,
  high24h: 105100,
  low24h: 101200,
  rank: 1,
  sparkline: spark(98000, 280),
};

const sol: Coin = {
  id: "solana",
  symbol: "SOL",
  name: "Solana",
  image: icon("#14f195"),
  price: 218.6,
  change1h: 0.45,
  change24h: -3.18,
  change7d: 12.4,
  marketCap: 1.04e11,
  volume24h: 6.4e9,
  high24h: 229.8,
  low24h: 214.3,
  rank: 3,
  sparkline: spark(228, -0.4),
};

export const Bitcoin = () => (
  <div style={{ height: 360, background: "#0a0c0f" }}>
    <PriceChart coin={btc} />
  </div>
);

export const Solana = () => (
  <div style={{ height: 360, background: "#0a0c0f" }}>
    <PriceChart coin={sol} />
  </div>
);
