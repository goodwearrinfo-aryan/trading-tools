import { NewsFeed, type NewsItem } from "crypto-terminal-ui";

const now = Math.floor(Date.now() / 1000);

const item = (
  id: string,
  title: string,
  source: string,
  secondsAgo: number,
  categories: string
): NewsItem => ({
  id,
  title,
  url: "https://example.com/news/" + id,
  source,
  publishedAt: now - secondsAgo,
  body: "",
  imageUrl: "",
  categories,
});

const news: NewsItem[] = [
  item("n1", "Spot Bitcoin ETFs log $812M of net inflows, largest single day since March", "CoinDesk", 540, "BTC|ETF"),
  item("n2", "Ethereum's Fusaka upgrade clears final testnet, mainnet activation slated for July", "The Block", 1860, "ETH|Technology"),
  item("n3", "Coinbase to list Hyperliquid's HYPE token on its main exchange", "Reuters", 4500, "Exchange|Listing"),
  item("n4", "Solana DEX volumes top $9B in 24 hours as memecoin activity rebounds", "The Block", 7800, "SOL|DeFi"),
  item("n5", "CFTC chair signals openness to leveraged crypto spot trading on regulated venues", "Reuters", 14400, "Regulation"),
  item("n6", "Tether mints another $1B USDT on Tron, exchange reserves climb", "CoinDesk", 26100, "Stablecoin"),
  item("n7", "MicroStrategy adds 4,250 BTC, total holdings cross 610,000 coins", "Bloomberg", 54000, "BTC|Institutions"),
];

export const Default = () => (
  <div style={{ height: 280, background: "#0a0c0f" }}>
    <NewsFeed news={news} />
  </div>
);

export const Empty = () => (
  <div style={{ height: 160, background: "#0a0c0f" }}>
    <NewsFeed news={[]} />
  </div>
);
