import { Sparkline } from "crypto-terminal-ui";

const up = [42.1, 42.4, 42.2, 42.9, 43.3, 43.1, 43.8, 44.2, 44.0, 44.9, 45.4, 45.2, 46.1];
const down = [3.42, 3.4, 3.35, 3.36, 3.29, 3.22, 3.24, 3.15, 3.1, 3.05, 3.02, 2.94, 2.9];
const choppy = [98, 104, 96, 109, 101, 93, 107, 99, 111, 95, 103, 97, 106];

export const Uptrend = () => (
  <div style={{ padding: 12, background: "#0a0c0f", display: "inline-block" }}>
    <Sparkline data={up} />
  </div>
);

export const Downtrend = () => (
  <div style={{ padding: 12, background: "#0a0c0f", display: "inline-block" }}>
    <Sparkline data={down} />
  </div>
);

export const Volatile = () => (
  <div style={{ padding: 12, background: "#0a0c0f", display: "inline-block" }}>
    <Sparkline data={choppy} />
  </div>
);

export const LargePanel = () => (
  <div style={{ padding: 12, background: "#0a0c0f", display: "inline-block" }}>
    <Sparkline data={up} width={280} height={64} />
  </div>
);
