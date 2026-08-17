#!/usr/bin/env node
const readline = require("readline");

const BIRDEYE_API_KEY = process.env.BIRDEYE_API_KEY || "";
const BASE = "https://public-api.birdeye.so";

function headers(chain = "solana") {
  return {
    "X-API-KEY": BIRDEYE_API_KEY,
    "x-chain": chain,
    "Content-Type": "application/json",
  };
}

async function birdeyeGet(path, chain = "solana") {
  const res = await fetch(`${BASE}${path}`, { headers: headers(chain) });
  if (!res.ok) throw new Error(`Birdeye ${res.status}: ${await res.text()}`);
  return res.json();
}

const TOOLS = [
  {
    name: "birdeye_token_overview",
    description: "Get price, market cap, volume, and metadata for a token by address",
    inputSchema: {
      type: "object",
      properties: {
        address: { type: "string", description: "Token contract address" },
        chain: { type: "string", description: "Chain (solana, ethereum, bsc, arbitrum, base, polygon). Default: solana", default: "solana" },
      },
      required: ["address"],
    },
  },
  {
    name: "birdeye_token_price",
    description: "Get current price of a token",
    inputSchema: {
      type: "object",
      properties: {
        address: { type: "string" },
        chain: { type: "string", default: "solana" },
      },
      required: ["address"],
    },
  },
  {
    name: "birdeye_token_security",
    description: "Get security/rug-pull risk info for a token",
    inputSchema: {
      type: "object",
      properties: {
        address: { type: "string" },
        chain: { type: "string", default: "solana" },
      },
      required: ["address"],
    },
  },
  {
    name: "birdeye_ohlcv",
    description: "Get OHLCV candlestick data for a token",
    inputSchema: {
      type: "object",
      properties: {
        address: { type: "string" },
        resolution: { type: "string", description: "1m,5m,15m,30m,1H,2H,4H,6H,8H,12H,1D,3D,1W,1M", default: "1H" },
        from: { type: "number", description: "Unix timestamp start" },
        to: { type: "number", description: "Unix timestamp end" },
        chain: { type: "string", default: "solana" },
      },
      required: ["address"],
    },
  },
  {
    name: "birdeye_trades",
    description: "Get recent trades for a token",
    inputSchema: {
      type: "object",
      properties: {
        address: { type: "string" },
        limit: { type: "number", default: 20 },
        chain: { type: "string", default: "solana" },
      },
      required: ["address"],
    },
  },
  {
    name: "birdeye_top_traders",
    description: "Get top traders for a token by PnL",
    inputSchema: {
      type: "object",
      properties: {
        address: { type: "string" },
        time_frame: { type: "string", description: "today,yesterday,1W,1M", default: "today" },
        chain: { type: "string", default: "solana" },
      },
      required: ["address"],
    },
  },
  {
    name: "birdeye_wallet_portfolio",
    description: "Get token holdings and USD value for a wallet",
    inputSchema: {
      type: "object",
      properties: {
        wallet: { type: "string", description: "Wallet address" },
        chain: { type: "string", default: "solana" },
      },
      required: ["wallet"],
    },
  },
  {
    name: "birdeye_search_token",
    description: "Search tokens by name or symbol",
    inputSchema: {
      type: "object",
      properties: {
        keyword: { type: "string" },
        chain: { type: "string", default: "solana" },
        limit: { type: "number", default: 10 },
      },
      required: ["keyword"],
    },
  },
  {
    name: "birdeye_trending_tokens",
    description: "Get trending tokens sorted by volume/price change",
    inputSchema: {
      type: "object",
      properties: {
        sort_by: { type: "string", description: "volume24hUSD, priceChange24hPercent, trade24h", default: "volume24hUSD" },
        sort_type: { type: "string", default: "desc" },
        limit: { type: "number", default: 20 },
        chain: { type: "string", default: "solana" },
      },
    },
  },
];

async function callTool(name, args) {
  const chain = args.chain || "solana";
  switch (name) {
    case "birdeye_token_overview":
      return birdeyeGet(`/defi/token_overview?address=${args.address}`, chain);
    case "birdeye_token_price":
      return birdeyeGet(`/defi/price?address=${args.address}`, chain);
    case "birdeye_token_security":
      return birdeyeGet(`/defi/token_security?address=${args.address}`, chain);
    case "birdeye_ohlcv": {
      const now = Math.floor(Date.now() / 1000);
      const from = args.from || now - 86400;
      const to = args.to || now;
      return birdeyeGet(
        `/defi/ohlcv?address=${args.address}&type=${args.resolution || "1H"}&time_from=${from}&time_to=${to}`,
        chain
      );
    }
    case "birdeye_trades":
      return birdeyeGet(`/defi/txs/token?address=${args.address}&limit=${args.limit || 20}`, chain);
    case "birdeye_top_traders":
      return birdeyeGet(`/defi/v2/tokens/top_traders?address=${args.address}&time_frame=${args.time_frame || "today"}`, chain);
    case "birdeye_wallet_portfolio":
      return birdeyeGet(`/v1/wallet/token_list?wallet=${args.wallet}`, chain);
    case "birdeye_search_token":
      return birdeyeGet(`/defi/v3/search?keyword=${encodeURIComponent(args.keyword)}&target=token&sort_by=volume_24h_usd&sort_type=desc&offset=0&limit=${args.limit || 10}`, chain);
    case "birdeye_trending_tokens":
      return birdeyeGet(
        `/defi/tokenlist?sort_by=${args.sort_by || "volume24hUSD"}&sort_type=${args.sort_type || "desc"}&offset=0&limit=${args.limit || 20}`,
        chain
      );
    default:
      throw new Error(`Unknown tool: ${name}`);
  }
}

// MCP JSON-RPC over stdio
const rl = readline.createInterface({ input: process.stdin, terminal: false });
const respond = (obj) => process.stdout.write(JSON.stringify(obj) + "\n");

rl.on("line", async (line) => {
  let msg;
  try { msg = JSON.parse(line); } catch { return; }

  const { id, method, params } = msg;

  if (method === "initialize") {
    return respond({
      jsonrpc: "2.0", id,
      result: {
        protocolVersion: "2024-11-05",
        capabilities: { tools: {} },
        serverInfo: { name: "birdeye", version: "1.0.0" },
      },
    });
  }

  if (method === "tools/list") {
    return respond({ jsonrpc: "2.0", id, result: { tools: TOOLS } });
  }

  if (method === "tools/call") {
    try {
      const data = await callTool(params.name, params.arguments || {});
      return respond({
        jsonrpc: "2.0", id,
        result: { content: [{ type: "text", text: JSON.stringify(data, null, 2) }] },
      });
    } catch (e) {
      return respond({
        jsonrpc: "2.0", id,
        result: { content: [{ type: "text", text: `Error: ${e.message}` }], isError: true },
      });
    }
  }

  // notifications/initialized and others — no response needed
});
