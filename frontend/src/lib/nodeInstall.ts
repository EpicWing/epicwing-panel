// Install commands for a new node, shared by the node list and the node page.
// The panel address comes from the browser. The token is passed as an environment
// variable so it does not show up as an argument of the installer.
const INSTALL_URL = "https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh";
const WINDOWS_URL =
  "https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows.ps1";

export type NodePlatform = "linux" | "windows";

export function installCommand(token: string, panel: string = window.location.origin): string {
  // Escape single quotes, even though a token should never contain them
  const safe = token.replace(/'/g, "'\\''");
  // Run as root. bash <(...) keeps stdin on the terminal, same form as in the README
  return `EPICWING_ENROLL_TOKEN='${safe}' bash <(curl -fsSL ${INSTALL_URL}) node --panel ${panel}`;
}

// PowerShell as administrator. The script reads everything from environment
// variables because "irm | iex" cannot pass arguments. The port range opens the
// Hyper-V firewall for the game ports of this node.
export function windowsInstallCommand(
  token: string,
  ports: { start: number; end: number } | null,
  panel: string = window.location.origin,
): string {
  const quote = (value: string) => `'${value.replace(/'/g, "''")}'`;
  const parts = [`$env:EPICWING_PANEL=${quote(panel)}`, `$env:EPICWING_ENROLL_TOKEN=${quote(token)}`];
  if (ports && ports.start > 0 && ports.end >= ports.start) {
    parts.push(`$env:EPICWING_PORTS=${quote(`${ports.start}-${ports.end}`)}`);
  }
  parts.push(`irm ${WINDOWS_URL} | iex`);
  return parts.join("; ");
}

export function commandFor(
  platform: NodePlatform,
  token: string,
  ports: { start: number; end: number } | null,
): string {
  return platform === "windows" ? windowsInstallCommand(token, ports) : installCommand(token);
}
