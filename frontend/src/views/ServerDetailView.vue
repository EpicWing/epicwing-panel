<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { whenVisible } from "../lib/visible";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";

import { ApiError, api } from "../api/client";
import AppLayout from "../components/AppLayout.vue";
import ConsoleOutput from "../components/ConsoleOutput.vue";
import AccessPanel from "../components/AccessPanel.vue";
import ActivityPanel from "../components/ActivityPanel.vue";
import FilesPanel from "../components/FilesPanel.vue";
import BackupsPanel from "../components/BackupsPanel.vue";
import DatabasesPanel from "../components/DatabasesPanel.vue";
import DomainsPanel from "../components/DomainsPanel.vue";
import SchedulesPanel from "../components/SchedulesPanel.vue";
import DdosPanel from "../components/DdosPanel.vue";
import BackupLimitField from "../components/BackupLimitField.vue";
import AutoRestartField from "../components/AutoRestartField.vue";
import ResourcesField from "../components/ResourcesField.vue";
import CardBackgroundField, { type CardBackgroundState } from "../components/CardBackgroundField.vue";
import PortsPanel from "../components/PortsPanel.vue";
import NodeTransferPanel from "../components/NodeTransferPanel.vue";
import PageHelp from "../components/PageHelp.vue";
import Modal from "../components/Modal.vue";
import StartupPanel from "../components/StartupPanel.vue";
import { type ConsoleFrame, useServerConsole } from "../composables/useServerConsole";
import { auth } from "../stores/auth";

interface Allocation {
  ip: string;
  port: number;
  is_primary: boolean;
}

interface ServerData extends CardBackgroundState {
  id: string;
  name: string;
  description: string;
  status: string;
  last_error: string | null;
  memory_mb: number;
  cpus: number;
  disk_mb: number;
  backup_limit: number;
  auto_restart: "off" | "crash" | "always";
  auto_restart_delay: number;
  auto_restart_max_failures: number;
  restart_due_at: string | null;
  image: string;
  startup_command: string;
  node_name: string;
  egg_name: string;
  allocations: Allocation[];
  permissions?: string[];
  live_disk_used_bytes?: number | null;
}

const route = useRoute();
const router = useRouter();
const { t } = useI18n();
const server = ref<ServerData | null>(null);
const permissions = ref<string[]>([]);
const active = ref("home");
const command = ref("");
const error = ref("");
// Raw node text for admins (the backend leaves it out for everyone else).
const errorTechnical = ref("");
const metrics = ref({ cpu: 0, ram: 0, disk: 0, rx: 0, tx: 0 });
const startedAt = ref<string | null>(null);
const nowTick = ref(Date.now());
const history = ref({ cpu: [] as number[], ram: [] as number[], disk: [] as number[], rx: [] as number[], tx: [] as number[] });
let previousNetwork: { rx: number; tx: number; at: number } | null = null;

const groups = [
  { title: "Overview", items: [["home", "Home"], ["activity", "Timeline"]] },
  { title: "Manage", items: [["files", "Files"], ["startup", "Launch"], ["networking", "Ports"], ["domains", "Domains"], ["ddos", "Traffic"], ["schedules", "Automations"]] },
  { title: "Data", items: [["databases", "Databases"], ["backups", "Backups"]] },
  { title: "Admin", items: [["users", "Access"], ["settings", "Settings"]] },
] as const;

// Which permission a tab needs. Tabs that are not listed are always shown.
const TAB_PERMISSION: Record<string, string> = {
  files: "files.read",
  startup: "startup.view",
  networking: "allocations.view",
  domains: "domains.manage",
  schedules: "schedules.view",
  databases: "databases.view",
  backups: "backups.view",
  users: "access.view",
  settings: "settings.view",
};

function tabVisible(key: string): boolean {
  // Without a permission list every tab stays visible. The backend checks anyway.
  if (permissions.value.length === 0) return true;
  // Settings also holds moving, reinstalling and deleting, so any settings permission shows it.
  if (key === "settings") return permissions.value.some((p) => p.startsWith("settings."));
  const needed = TAB_PERMISSION[key];
  return !needed || permissions.value.includes(needed);
}

const visibleGroups = computed(() =>
  groups
    .map((group) => ({ ...group, items: group.items.filter(([key]) => tabVisible(key)) }))
    .filter((group) => group.items.length > 0),
);

// Line icons (24x24) for the sidebar, without an extra library.
const NAV_ICONS: Record<string, string> = {
  home: "M3 11l9-8 9 8 M5 10v10h14V10 M10 20v-6h4v6",
  activity: "M22 12h-4l-3 9L9 3l-3 9H2",
  files: "M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z",
  startup: "M5 3l14 9-14 9V3z",
  networking: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z M2 12h20 M12 2a15 15 0 0 1 0 20 M12 2a15 15 0 0 0 0 20",
  schedules: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z M12 6v6l4 2",
  ddos: "M7 17V7 M4 10l3-3 3 3 M17 7v10 M14 14l3 3 3-3",
  domains: "M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7 M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7",
  databases: "M3 6c0-1.7 4-3 9-3s9 1.3 9 3-4 3-9 3-9-1.3-9-3z M21 12c0 1.7-4 3-9 3s-9-1.3-9-3 M3 6v12c0 1.7 4 3 9 3s9-1.3 9-3V6",
  backups: "M21 8v13H3V8 M1 3h22v5H1z M10 12h4",
  users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M22 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75",
  settings: "M4 21v-7 M4 10V3 M12 21v-9 M12 8V3 M20 21v-5 M20 12V3 M1 14h6 M9 8h6 M17 16h6",
};

function navIcon(key: string): string {
  return NAV_ICONS[key] ?? "M12 12h.01";
}

const ipCopied = ref(false);

function fallbackCopy(text: string): boolean {
  // navigator.clipboard needs HTTPS or localhost, so plain HTTP panels use this.
  const area = document.createElement("textarea");
  area.value = text;
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  document.body.removeChild(area);
  return ok;
}

async function copyIp(): Promise<void> {
  const a = server.value?.allocations[0];
  if (!a) {
    return;
  }
  const text = `${a.ip}:${a.port}`;
  let ok = false;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch {
    ok = fallbackCopy(text);
  }
  if (ok) {
    ipCopied.value = true;
    setTimeout(() => {
      ipCopied.value = false;
    }, 1500);
  }
}

function reloadPage(): void {
  window.location.reload();
}

function onAllocationsChanged(rows: Allocation[]): void {
  if (server.value) server.value.allocations = rows;
}

function message(cause: unknown): string {
  return cause instanceof ApiError ? cause.message : t("common.unreachable");
}

function technical(cause: unknown): string {
  return cause instanceof ApiError ? (cause.technical ?? "") : "";
}

// The message under the console: a fresh error first, then the stored reason of an error state.
function shownError(): string {
  return (
    error.value ||
    consoleError.value ||
    (server.value?.status === "error" ? (server.value.last_error ?? "") : "")
  );
}

// Very low but non-zero load would show as 0.0%, so it is shown as 0.1% instead.
function formatCpu(value: number): string {
  if (!(value > 0)) return "0.0%";
  return `${Math.max(0.1, value).toFixed(1)}%`;
}

function formatBytes(value: number): string {
  if (!value) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let amount = value;
  let unit = 0;
  while (amount >= 1024 && unit < units.length - 1) {
    amount /= 1024;
    unit += 1;
  }
  return `${amount >= 10 || unit === 0 ? amount.toFixed(0) : amount.toFixed(1)} ${units[unit]}`;
}

function pushHistory(key: keyof typeof history.value, value: number): void {
  const values = history.value[key];
  values.push(value);
  if (values.length > 60) values.shift();
}

// rx and tx share one scale (floor 1 KiB/s) so an idle connection stays flat.
function scalePeak(key: string, values: number[]): number {
  const top = Math.max(0, ...values);
  if (key === "ram") {
    const limit = (server.value?.memory_mb ?? 0) * 1024 * 1024;
    if (values.length === 0 && limit > 0) return limit;
    // Follow the data, not the memory limit, so a small process stays visible.
    const peak = Math.max(top * 1.25, 32 * 1024 * 1024);
    return limit > 0 ? Math.max(Math.min(peak, limit), top) : peak;
  }
  if (key === "cpu") return Math.max(top * 1.25, 0.2);
  if (key !== "rx" && key !== "tx") return Math.max(top, 1);
  return Math.max(...history.value.rx, ...history.value.tx, 1024);
}

// A new run starts with empty charts: reset when the server goes from stopped to starting/running.
function setStatus(next: string): void {
  if (!server.value) return;
  const wasOnline = isOnline();
  server.value.status = next;
  if (!wasOnline && isOnline()) {
    history.value = { cpu: [], ram: [], disk: [], rx: [], tx: [] }; metrics.value = { cpu: 0, ram: 0, disk: 0, rx: 0, tx: 0 };
    startedAt.value = null;
  }
}

function uptimeText(): string {
  const iso = startedAt.value;
  if (!isOnline() || !iso) return "0h 0m 0s";
  const started = Date.parse(iso.replace(/(\.\d{3})\d+/, "$1"));
  if (Number.isNaN(started)) return "0h 0m 0s";
  const seconds = Math.max(0, Math.floor((nowTick.value - started) / 1000));
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m ${seconds % 60}s`;
}

function smoothPath(points: string, area = 0): string {
  const pts = points.split(" ").map((point) => point.split(",").map(Number));
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1];
    const [x1, y1] = pts[i];
    const mid = (x0 + x1) / 2;
    d += ` C${mid},${y0} ${mid},${y1} ${x1},${y1}`;
  }
  return area ? `${d} L${pts[pts.length - 1][0]},72 L${pts[0][0]},72 Z` : d;
}

const nameDraft = ref<string | null>(null);
const sftpOpen = ref(false);
const sftp = ref<{ username: string; host: string | null; port: number; write: boolean } | null>(null);

watch(
  () => server.value?.id,
  async (id) => {
    sftp.value = null;
    if (!id) return;
    try {
      const all = await api<
        { server_id: string; username: string; host: string | null; port: number; write: boolean }[]
      >("/ssh-keys/connections");
      sftp.value = all.find((row) => row.server_id === id) ?? null;
    } catch {
      sftp.value = null;
    }
  },
  { immediate: true },
);
const savingName = ref(false);
const nameError = ref("");
const nameSaved = ref(false);

function mayRename(): boolean {
  return permissions.value.length === 0 || permissions.value.includes("settings.update");
}

function mayTransfer(): boolean {
  return permissions.value.length === 0 || permissions.value.includes("settings.transfer");
}

function mayReinstall(): boolean {
  return permissions.value.length === 0 || permissions.value.includes("settings.reinstall");
}

function nameChanged(): boolean {
  const draft = (nameDraft.value ?? "").trim();
  return nameDraft.value !== null && draft.length > 0 && draft !== server.value?.name;
}

async function saveName(): Promise<void> {
  if (!server.value || !nameChanged() || savingName.value) return;
  savingName.value = true;
  nameError.value = "";
  nameSaved.value = false;
  try {
    const updated = await api<{ name: string }>(`/servers/${server.value.id}`, {
      method: "PATCH",
      body: { name: (nameDraft.value ?? "").trim() },
    });
    if (server.value) server.value.name = updated.name;
    nameDraft.value = null;
    nameSaved.value = true;
  } catch (cause) {
    nameError.value = message(cause);
  } finally {
    savingName.value = false;
  }
}

const reinstalling = ref(false);
const reinstallError = ref("");
const reinstallTechnical = ref("");

function canReinstall(): boolean {
  return !reinstalling.value && ["new", "offline", "error"].includes(server.value?.status ?? "");
}

async function reinstall(): Promise<void> {
  if (!server.value || !canReinstall()) return;
  // A server that was never installed has nothing to overwrite, so no confirmation.
  const ok =
    server.value.status === "new" ||
    window.confirm(
      `Reinstall ${server.value.name}? The container is replaced and the installation script runs again. This can overwrite files.`,
    );
  if (!ok) return;
  reinstalling.value = true;
  reinstallError.value = "";
  reinstallTechnical.value = "";
  try {
    const updated = await api<{ status: string; last_error: string | null }>(
      `/servers/${server.value.id}/install`,
      { method: "POST" },
    );
    setStatus(updated.status);
    if (server.value) server.value.last_error = updated.last_error;
  } catch (cause) {
    reinstallError.value = message(cause);
    reinstallTechnical.value = technical(cause);
    // A failed install leaves the server in the error state.
    try {
      if (server.value) {
        const fresh = await api<ServerData>(`/servers/${server.value.id}`);
        setStatus(fresh.status);
        server.value.last_error = fresh.last_error;
      }
    } catch {
      // The old state stays on screen.
    }
  } finally {
    reinstalling.value = false;
  }
}

// Deleting the server. The name has to be typed, like on GitHub.
const deleteConfirm = ref("");
const deleting = ref(false);
const deleteError = ref("");

function canDelete(): boolean {
  return (
    !deleting.value &&
    ["new", "offline", "error"].includes(server.value?.status ?? "") &&
    deleteConfirm.value.trim() === server.value?.name
  );
}

async function deleteServer(): Promise<void> {
  if (!server.value || !canDelete()) return;
  deleting.value = true;
  deleteError.value = "";
  try {
    await api<void>(`/servers/${server.value.id}`, { method: "DELETE" });
    await router.push("/");
  } catch (cause) {
    deleteError.value = message(cause);
  } finally {
    deleting.value = false;
  }
}

function isOnline(): boolean {
  return server.value?.status === "running" || server.value?.status === "starting";
}

// Axis labels follow the scaling of the line: top = peak, middle = half, bottom = 0.
function axisLabel(key: string, fraction: number): string {
  const values = history.value[key as keyof typeof history.value] ?? [];
  const max = isOnline() && values.length > 0 ? scalePeak(key, values) : key === "cpu" ? 1 : key === "ram" && (server.value?.memory_mb ?? 0) > 0 ? scalePeak(key, []) : 0;
  const value = max * fraction;
  if (key === "cpu") return formatCpu(value);
  if (value > 0) return formatBytes(value);
  return fraction === 0 ? formatBytes(0) : "";
}

function chartPoints(key: string): string {
  const values = history.value[key as keyof typeof history.value] ?? [];
  if (!isOnline() || values.length === 0) return "0,72 300,72";
  if (values.length === 1) {
    const y = 72 - (values[0] / scalePeak(key, values)) * 64;
    return `0,${y} 300,${y}`;
  }
  const max = scalePeak(key, values);
  return values.map((value, index) => `${300 - (values.length - 1 - index) * (300 / 59)},${72 - (value / max) * 64}`).join(" ");
}

function networkAxisLabel(fraction: number): string {
  const peak = isOnline() ? Math.max(...history.value.rx, ...history.value.tx, 1024) : 0;
  const value = peak * fraction;
  if (value > 0) return formatBytes(value);
  return fraction === 0 ? formatBytes(0) : "";
}

function networkPoints(key: "rx" | "tx"): string {
  return chartPoints(key)
    .split(" ")
    .map((point) => {
      const [x, y] = point.split(",");
      return `${Number(x) * 3},${y}`;
    })
    .join(" ");
}

// New point: the lines slide one step to the left.
const chartTick = ref(0);
watch(history, () => { chartTick.value++; }, { deep: true });

interface HistorySample {
  t: number;
  cpu_percent: number;
  memory_used_bytes: number;
  disk_used_bytes: number;
  network_rx_bytes: number;
  network_tx_bytes: number;
  started_at?: string | null;
}

function handleFrame(frame: ConsoleFrame): void {
  if (frame.type === "stats") {
    const stats = frame as ConsoleFrame & {
      cpu_percent: number;
      memory_used_bytes: number;
      disk_used_bytes: number;
      network_rx_bytes: number;
      network_tx_bytes: number;
      started_at?: string;
    };
    const now = Date.now();
    let rxRate = 0;
    let txRate = 0;
    if (previousNetwork) {
      const seconds = Math.max(0.1, (now - previousNetwork.at) / 1000);
      rxRate = Math.max(0, (stats.network_rx_bytes - previousNetwork.rx) / seconds);
      txRate = Math.max(0, (stats.network_tx_bytes - previousNetwork.tx) / seconds);
    }
    previousNetwork = { rx: stats.network_rx_bytes, tx: stats.network_tx_bytes, at: now };
    metrics.value = { cpu: stats.cpu_percent, ram: stats.memory_used_bytes, disk: stats.disk_used_bytes, rx: rxRate, tx: txRate };
    pushHistory("cpu", stats.cpu_percent);
    pushHistory("ram", stats.memory_used_bytes);
    pushHistory("disk", stats.disk_used_bytes);
    pushHistory("rx", rxRate);
    pushHistory("tx", txRate);
    if (stats.started_at) startedAt.value = stats.started_at;
  }
  if (frame.type === "history") {
    const samples = (frame as ConsoleFrame & { samples?: HistorySample[] }).samples ?? [];
    if (samples.length > 1) {
      const next: typeof history.value = { cpu: [], ram: [], disk: [], rx: [], tx: [] };
      for (let i = 1; i < samples.length; i += 1) {
        const prev = samples[i - 1];
        const cur = samples[i];
        const seconds = Math.max(0.1, (cur.t - prev.t) / 1000);
        next.cpu.push(cur.cpu_percent);
        next.ram.push(cur.memory_used_bytes);
        next.disk.push(cur.disk_used_bytes);
        next.rx.push(Math.max(0, (cur.network_rx_bytes - prev.network_rx_bytes) / seconds));
        next.tx.push(Math.max(0, (cur.network_tx_bytes - prev.network_tx_bytes) / seconds));
      }
      for (const key of Object.keys(next) as (keyof typeof next)[]) next[key] = next[key].slice(-60);
      history.value = next;
      const last = samples[samples.length - 1];
      // Show the numbers and the uptime right away, not only with the next stats frame.
      metrics.value = {
        cpu: last.cpu_percent,
        ram: last.memory_used_bytes,
        disk: last.disk_used_bytes,
        rx: next.rx[next.rx.length - 1] ?? 0,
        tx: next.tx[next.tx.length - 1] ?? 0,
      };
      if (last.started_at) startedAt.value = last.started_at;
      previousNetwork = { rx: last.network_rx_bytes, tx: last.network_tx_bytes, at: Date.now() };
    }
  }
  if (frame.type === "status" && frame.status && server.value) setStatus(frame.status);
}

const {
  lines,
  status: connection,
  error: consoleError,
  connect: connectConsole,
  clear: clearConsole,
  send,
} = useServerConsole({ onFrame: handleFrame });

function sendCommand(): void {
  if (send(command.value)) command.value = "";
}

// Games that wait until a EULA or rules are accepted. One entry per game: how the
// console message looks and how to accept. Either the game stops and a line in a
// file has to change (file, from, to), or it keeps running and waits for an answer
// in the console (answer).
interface AcceptRule {
  id: string;
  title: string;
  text: string;
  link?: string;
  detect: RegExp;
  file?: string;
  from?: RegExp;
  to?: string;
  answer?: string;
}

const ACCEPT_RULES: AcceptRule[] = [
  {
    id: "minecraft-eula",
    title: "Minecraft EULA",
    text: "This server stopped because the Minecraft EULA has not been accepted. By accepting, you agree to the EULA of Mojang and Microsoft.",
    link: "https://aka.ms/MinecraftEULA",
    detect: /agree to the EULA/i,
    file: "eula.txt",
    from: /^eula\s*=\s*false/im,
    to: "eula=true",
  },
  {
    id: "scpsl-eula",
    title: "SCP: Secret Laboratory EULA",
    text: "This server waits until the SCP: Secret Laboratory EULA is accepted. By accepting, you agree to the EULA of Northwood Studios.",
    link: "https://link.scpslgame.com/eula",
    detect: /Do you accept the EULA\? \[yes\/no\]/i,
    answer: "yes",
  },
];

const acceptDismissed = ref<string[]>([]);
// Id of the rule whose file still says "not accepted" (set by checkAcceptFiles).
const acceptFromFile = ref<string | null>(null);
const acceptBusy = ref(false);
const acceptError = ref("");

const acceptRule = computed<AcceptRule | null>(() => {
  const state = server.value?.status;
  if (!state) return null;
  const stopped = !["running", "starting", "installing", "new"].includes(state);
  const tail = lines.value
    .slice(-60)
    .map((line) => line.segments.map((segment) => segment.text).join(""))
    .join("\n");
  return (
    ACCEPT_RULES.find((rule) => {
      if (acceptDismissed.value.includes(rule.id)) return false;
      // Console answers only make sense while the game is up and asking.
      if (rule.answer) return state === "starting" && rule.detect.test(tail);
      return stopped && (rule.detect.test(tail) || acceptFromFile.value === rule.id);
    }) ?? null
  );
});

async function acceptAndStart(rule: AcceptRule): Promise<void> {
  if (!server.value || acceptBusy.value) return;
  acceptBusy.value = true;
  acceptError.value = "";
  try {
    if (rule.answer) {
      if (!send(rule.answer)) {
        acceptError.value = "The console is not connected. Try again in a moment.";
        return;
      }
      acceptDismissed.value.push(rule.id);
      return;
    }
    if (!rule.file || !rule.from || rule.to === undefined) return;
    const base = `/servers/${server.value.id}/files`;
    const chunk = await api<{ data: string }>(
      `${base}/content?path=${encodeURIComponent(rule.file)}&offset=0&length=8192`,
    );
    const text = new TextDecoder().decode(Uint8Array.from(atob(chunk.data), (c) => c.charCodeAt(0)));
    if (!rule.from.test(text)) {
      acceptError.value = `${rule.file} has no line to accept. Open Files and check it by hand.`;
      return;
    }
    let binary = "";
    new TextEncoder().encode(text.replace(rule.from, rule.to)).forEach((byte) => {
      binary += String.fromCharCode(byte);
    });
    await api(`${base}/content`, {
      method: "PUT",
      body: { path: rule.file, offset: 0, data: btoa(binary), create: true, truncate: true },
    });
    acceptDismissed.value.push(rule.id);
    await power("start");
  } catch (cause) {
    acceptError.value = message(cause);
  } finally {
    acceptBusy.value = false;
  }
}

// The console tail can miss the message (page opened after the stop, lost websocket frame).
// So a stopped server also gets its accept files checked: if one still says "not accepted",
// the dialog opens.
async function checkAcceptFiles(): Promise<void> {
  const current = server.value;
  acceptFromFile.value = null;
  if (!current || !["offline", "error"].includes(current.status)) return;
  for (const rule of ACCEPT_RULES) {
    if (!rule.file || !rule.from) continue;
    try {
      const chunk = await api<{ data: string }>(
        `/servers/${current.id}/files/content?path=${encodeURIComponent(rule.file)}&offset=0&length=8192`,
      );
      const text = new TextDecoder().decode(Uint8Array.from(atob(chunk.data), (c) => c.charCodeAt(0)));
      const stillStopped =
        server.value?.id === current.id && ["offline", "error"].includes(server.value?.status ?? "");
      if (stillStopped && rule.from.test(text)) {
        acceptFromFile.value = rule.id;
        return;
      }
    } catch {
      // No such file (not this kind of server) or no access: nothing to offer.
    }
  }
}

watch(
  () => [server.value?.id, server.value?.status],
  () => {
    void checkAcceptFiles();
  },
);

let statusTimer: number | undefined;

// Polls the stored status so the buttons never depend on a single websocket event.
async function refreshStatus(): Promise<void> {
  if (!server.value) return;
  try {
    const fresh = await api<ServerData>(`/servers/${server.value.id}`);
    if (server.value && server.value.id === fresh.id) setStatus(fresh.status);
    if (
      server.value &&
      server.value.id === fresh.id &&
      ["installing", "starting", "running"].includes(fresh.status) &&
      ["error", "closed"].includes(connection.value)
    ) {
      void connectConsole(fresh.id);
    }
  } catch {
    // The next poll tries again.
  }
}

onMounted(() => {
  statusTimer = window.setInterval(whenVisible(refreshStatus), 3000);
});
let clockTimer: number | undefined;
onMounted(() => {
  clockTimer = window.setInterval(() => {
    nowTick.value = Date.now();
  }, 1000);
});
onBeforeUnmount(() => {
  window.clearInterval(statusTimer);
  window.clearInterval(clockTimer);
});

const powerBusy = ref<string | null>(null);

async function power(action: "start" | "restart" | "stop" | "kill"): Promise<void> {
  if (!server.value || powerBusy.value !== null) return;
  if (action === "restart") {
    history.value = { cpu: [], ram: [], disk: [], rx: [], tx: [] }; metrics.value = { cpu: 0, ram: 0, disk: 0, rx: 0, tx: 0 };
    startedAt.value = null;
  }
  if (action === "start") {
    clearConsole();
    startedAt.value = null;
    history.value = { cpu: [], ram: [], disk: [], rx: [], tx: [] }; metrics.value = { cpu: 0, ram: 0, disk: 0, rx: 0, tx: 0 };
  }
  powerBusy.value = action;
  error.value = "";
  errorTechnical.value = "";
  try {
    server.value = await api<ServerData>(`/servers/${server.value.id}/power`, {
      method: "POST",
      body: { action },
    });
  } catch (cause) {
    error.value = message(cause);
    errorTechnical.value = technical(cause);
    // The backend may have moved the server to the error state; show its real state.
    try {
      if (server.value) {
        const fresh = await api<ServerData>(`/servers/${server.value.id}`);
        setStatus(fresh.status);
        server.value.last_error = fresh.last_error;
      }
    } catch {
      // The old state stays on screen.
    }
  } finally {
    powerBusy.value = null;
  }
}

onMounted(async () => {
  try {
    server.value = await api<ServerData>(`/servers/${String(route.params.id)}`);
    permissions.value = server.value.permissions ?? [];
    await connectConsole(String(route.params.id));
  } catch (cause) {
    error.value = message(cause);
  }
});

</script>

<template>
  <AppLayout wide minimal hero :hide-header="active !== 'home'" :title="server?.name ?? 'Server'">
    <template #sidebar>
      <button class="mb-7 flex w-full items-center gap-2 px-3 py-2 text-sm text-ink-400 transition hover:text-ink-100" @click="router.push('/')">
        <span aria-hidden="true">←</span>
        Back to servers
      </button>
      <div v-for="group in visibleGroups" :key="group.title" class="mb-5 last:mb-0">
        <p class="mb-1.5 px-3 text-[10px] font-semibold uppercase tracking-wider text-ink-500">{{ group.title }}</p>
        <button
          v-for="item in group.items"
          :key="item[0]"
          class="mb-0.5 flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-sm font-medium transition last:mb-0"
          :class="active === item[0] ? 'bg-accent-500/15 text-accent-300' : 'text-ink-200 hover:bg-ink-800 hover:text-ink-100'"
          @click="active = item[0]"
        >
            <svg viewBox="0 0 24 24" class="h-[18px] w-[18px] shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="navIcon(item[0])" /></svg>
            <span>{{ item[1] }}</span>
          </button>
      </div>
    </template>

    <template #sidebar-footer>
      <div class="mt-4 rounded-xl border border-ink-700 bg-ink-950 p-3">
        <p class="text-[10px] uppercase tracking-wider text-ink-400">Server</p>
        <p class="mt-1 truncate text-sm font-semibold text-ink-100">{{ server?.name || 'Server' }}</p>
      </div>
    </template>

    <template #actions>
      <div v-if="active === 'home'" class="flex w-full overflow-hidden rounded-xl border border-ink-700 shadow-lg shadow-black/20 sm:w-auto">
        <button class="flex-1 px-3 py-3 text-sm font-semibold transition sm:flex-none sm:px-6 disabled:cursor-not-allowed disabled:opacity-40" :class="server?.status === 'running' || server?.status === 'starting' ? 'text-ink-300' : 'bg-accent-500 text-ink-950 hover:bg-accent-400'" :disabled="server?.status === 'running' || server?.status === 'starting' || server?.status === 'new' || server?.status === 'installing' || powerBusy !== null" :title="server?.status === 'new' ? 'This server has not been installed yet' : undefined" @click="power('start')"><span v-if="powerBusy === 'start'" class="spinner mr-2"></span>Start</button>
        <button class="flex-1 border-l border-ink-700 px-3 py-3 text-sm font-semibold text-ink-100 transition hover:bg-ink-800 sm:flex-none sm:px-6 disabled:cursor-not-allowed disabled:opacity-40" :disabled="(server?.status !== 'running' && server?.status !== 'starting') || powerBusy !== null" @click="power('restart')"><span v-if="powerBusy === 'restart'" class="spinner mr-2"></span>Restart</button>
        <button class="flex-1 border-l px-3 py-3 text-sm font-semibold transition sm:flex-none sm:px-6 disabled:cursor-not-allowed disabled:opacity-40" :class="server?.status === 'running' || server?.status === 'starting' ? 'border-accent-400/30 bg-accent-500 text-ink-950 hover:bg-accent-400' : 'border-ink-700 text-ink-300'" :disabled="(server?.status !== 'running' && server?.status !== 'starting') || powerBusy !== null" @click="power('stop')"><span v-if="powerBusy === 'stop'" class="spinner mr-2"></span>Stop</button>
      </div>
    </template>

    <div v-if="server">
      <main class="min-w-0 space-y-3">
        <div v-if="acceptRule && active === 'home' && permissions.includes('files.write')" class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true">
          <div class="w-full max-w-md rounded-xl border border-ink-700 bg-ink-900 p-4 sm:p-6 shadow-2xl shadow-black/50">
            <h2 class="text-xl font-semibold text-ink-100">{{ acceptRule.title }}</h2>
            <p class="mt-3 text-sm text-ink-300">{{ acceptRule.text }}</p>
            <a v-if="acceptRule.link" :href="acceptRule.link" target="_blank" rel="noopener noreferrer" class="mt-3 inline-block text-sm text-ink-200 underline hover:text-ink-100">Read the full text</a>
            <p v-if="acceptError" class="mt-3 text-sm text-bad">{{ acceptError }}</p>
            <div class="mt-6 flex justify-end gap-3">
              <button class="rounded-lg border border-ink-700 px-4 py-2 text-sm text-ink-200 transition hover:bg-ink-800" @click="acceptDismissed.push(acceptRule.id)">Not now</button>
              <button class="rounded-lg bg-accent-500 px-4 py-2 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:opacity-50" :disabled="acceptBusy" @click="acceptAndStart(acceptRule)">{{ acceptBusy ? "Saving…" : acceptRule.answer ? "Accept" : "Accept and start" }}</button>
            </div>
          </div>
        </div>
        <div v-if="active === 'home'" class="flex flex-wrap items-center justify-start gap-3">
          <div>
            <span class="inline-flex items-center gap-2 rounded-full border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm font-medium text-ink-200 shadow-sm">
              <span class="h-2 w-2 rounded-full" :class="server.status === 'running' ? 'bg-ok' : server.status === 'starting' || server.status === 'installing' || server.status === 'transferring' ? 'bg-warn animate-pulse' : 'bg-bad'" />
              {{ server.status === 'running' ? 'Running' : server.status === 'starting' ? 'Starting' : server.status === 'error' ? 'Error' : server.status === 'new' ? 'Not installed' : server.status === 'installing' ? 'Installing' : server.status === 'transferring' ? 'Moving to another node' : 'Offline' }}
            </span>
          </div>
          <span class="inline-flex items-center rounded-full border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm font-medium text-ink-200 shadow-sm">Uptime: {{ uptimeText() }}</span>
        </div>

        <div v-if="active === 'home'" class="grid grid-cols-2 gap-3 xl:grid-cols-4">
          <div class="col-span-2 rounded-xl border border-ink-700 bg-ink-900 p-4 xl:col-span-1"><p class="text-xs uppercase text-ink-400">IP address</p><button type="button" class="mt-2 flex w-full cursor-pointer items-center gap-2 text-left" title="Click to copy" @click="copyIp"><span class="min-w-0 truncate font-mono text-lg font-semibold">{{ server.allocations[0]?.ip }}:{{ server.allocations[0]?.port }}</span><span class="shrink-0 text-xs text-accent-500" aria-live="polite">{{ ipCopied ? "Copied" : "" }}</span></button></div>
          <div class="rounded-xl border border-ink-700 bg-ink-900 p-4"><p class="text-xs uppercase text-ink-400">CPU usage</p><p class="mt-2 text-xl font-semibold">{{ server?.status === 'running' || server?.status === 'starting' ? formatCpu(metrics.cpu) : 'Offline' }}</p></div>
          <div class="rounded-xl border border-ink-700 bg-ink-900 p-4"><p class="text-xs uppercase text-ink-400">RAM usage</p><p class="mt-2 text-xl font-semibold">{{ server?.status === 'running' || server?.status === 'starting' ? formatBytes(metrics.ram) : 'Offline' }}</p></div>
          <div class="rounded-xl border border-ink-700 bg-ink-900 p-4"><p class="text-xs uppercase text-ink-400">Storage usage</p><p class="mt-2 text-xl font-semibold">{{ formatBytes(metrics.disk || server?.live_disk_used_bytes || 0) }}</p></div>
        </div>

        <p v-if="active === 'home' && server.status === 'new'" class="rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 text-sm text-ink-100">This server has not been installed yet. Open Settings and choose Install Server to set it up.</p>

        <section v-if="active === 'home'" class="overflow-hidden rounded-xl border border-ink-700 bg-ink-900">
          <ConsoleOutput :lines="lines" :placeholder="t('console.waiting')" :offline-text="server.status === 'running' || server.status === 'starting' || lines.length > 1 || lines[0]?.segments.length ? undefined : server.status === 'installing' ? 'EpicWing container: Installing server, this can take a few minutes...' : 'EpicWing container: Server marked as offline...'" class="h-[min(46vh,32rem)] min-h-[17rem]" />
          <p v-if="shownError()" class="border-t border-bad/30 bg-bad/10 px-4 py-2 text-xs text-bad">{{ shownError() }}</p>
          <details v-if="errorTechnical" class="border-t border-bad/30 bg-bad/10 px-4 py-2 text-xs text-bad"><summary class="cursor-pointer select-none">Technical details (visible to admins only)</summary><pre class="mt-2 whitespace-pre-wrap break-all font-mono">{{ errorTechnical }}</pre></details>
          <form class="flex gap-2 border-t border-ink-700 p-3" @submit.prevent="sendCommand">
            <input v-model="command" class="min-w-0 flex-1 rounded-md border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-sm outline-none focus:border-accent-500" :placeholder="server.status === 'installing' ? 'Installing… input is possible once the server is running' : 'Enter a command…'" :disabled="connection !== 'connected' || server.status === 'installing'" autocomplete="off" />
            <button class="rounded-md bg-accent-500 px-4 py-2 text-sm font-semibold text-ink-950 disabled:opacity-50" :disabled="!command.trim() || connection !== 'connected' || server.status === 'installing'">Send</button>
          </form>
        </section>

        <section v-if="active === 'home'" class="grid gap-4 lg:grid-cols-3">
          <div v-for="chart in [
            { key: 'cpu', title: 'CPU', value: (server.status === 'running' || server.status === 'starting') ? formatCpu(metrics.cpu) : 'Offline', color: 'var(--chart-cpu)' },
            { key: 'ram', title: 'RAM', value: (server.status === 'running' || server.status === 'starting') ? formatBytes(metrics.ram) : 'Offline', color: 'var(--chart-ram)' },
          ]" :key="chart.key" class="rounded-xl border border-ink-700 bg-ink-900 p-4">
            <div class="flex items-center justify-between"><p class="flex items-center gap-2 text-xs uppercase tracking-wider text-ink-400"><span class="h-2 w-2 rounded-full" :style="{ backgroundColor: chart.color }"></span>{{ chart.title }}</p><p class="font-mono text-sm">{{ chart.value }}</p></div>
            <div class="mt-3 flex gap-2"><div class="flex h-32 flex-col justify-between py-2 font-mono text-[10px] leading-none text-ink-500"><span>{{ axisLabel(chart.key, 1) }}</span><span>{{ axisLabel(chart.key, 0.5) }}</span><span>{{ axisLabel(chart.key, 0) }}</span></div><svg viewBox="0 0 300 80" class="h-32 min-w-0 flex-1" preserveAspectRatio="none" aria-hidden="true"><g :key="chartTick" :class="{ 'chart-glide': chartTick > 0 }" style="--glide: 5.085px"><path :d="smoothPath(chartPoints(chart.key), 300)" :fill="chart.color" fill-opacity="0.2" /><path :d="smoothPath(chartPoints(chart.key))" fill="none" :stroke="chart.color" stroke-width="2" vector-effect="non-scaling-stroke" /></g></svg></div>
          </div>
          <div class="rounded-xl border border-ink-700 bg-ink-900 p-4">
            <div class="flex items-center justify-between"><p class="text-xs uppercase tracking-wider text-ink-400">Network activity</p><p class="font-mono text-sm">↓ {{ formatBytes(metrics.rx) }}/s · ↑ {{ formatBytes(metrics.tx) }}/s</p></div>
            <div class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-400">
              <span class="flex items-center gap-1.5"><span class="h-2 w-2 rounded-full" style="background-color: var(--chart-rx)"></span>↓ Download (incoming)</span>
              <span class="flex items-center gap-1.5"><span class="h-2 w-2 rounded-full" style="background-color: var(--chart-tx)"></span>↑ Upload (outgoing)</span>
              <span class="text-ink-500">Both lines share one scale.</span>
            </div>
            <div class="mt-3 flex gap-2"><div class="flex h-32 flex-col justify-between py-2 font-mono text-[10px] leading-none text-ink-500"><span>{{ networkAxisLabel(1) }}</span><span>{{ networkAxisLabel(0.5) }}</span><span>{{ networkAxisLabel(0) }}</span></div><div class="min-w-0 flex-1"><svg viewBox="0 0 900 80" class="h-32 w-full" preserveAspectRatio="none" aria-hidden="true">
              <g :key="chartTick" :class="{ 'chart-glide': chartTick > 0 }" style="--glide: 15.254px"><path :d="smoothPath(networkPoints('rx'), 900)" fill="var(--chart-rx)" fill-opacity="0.2" /><path :d="smoothPath(networkPoints('rx'))" fill="none" stroke="var(--chart-rx)" stroke-width="2" vector-effect="non-scaling-stroke" />
              <path :d="smoothPath(networkPoints('tx'), 900)" fill="var(--chart-tx)" fill-opacity="0.2" /><path :d="smoothPath(networkPoints('tx'))" fill="none" stroke="var(--chart-tx)" stroke-width="2" vector-effect="non-scaling-stroke" /></g>
            </svg></div></div>
          </div>
        </section>

        <div v-else :key="active" class="tab-in">
          <div v-if="active === 'files'" class="space-y-6">
            <FilesPanel :server-id="server.id" :status="server.status">
              <template #actions>
                <button v-if="sftp" class="rounded-lg border border-ink-700 px-4 py-2 text-sm text-ink-200 hover:bg-ink-800" @click="sftpOpen = true">SFTP</button>
              </template>
            </FilesPanel>
            <Modal v-if="sftp" v-model="sftpOpen" title="SFTP">
              <p class="text-sm text-ink-400">Open this server's files in any SFTP program with your SSH key. Add a key under <RouterLink to="/ssh-keys" class="underline hover:text-ink-100">SSH Keys</RouterLink>.<span v-if="!sftp.write"> Your access is read only.</span> <PageHelp title="Connect with SFTP" :topics="['sftp', 'sftp-problems']" label="Step by step with FileZilla or WinSCP" /></p>
              <code class="mt-4 block select-all break-all rounded-md border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-xs">sftp -P {{ sftp.port }} {{ sftp.username }}@{{ sftp.host ?? "NODE-ADDRESS" }}</code>
            </Modal>
          </div>
          <DatabasesPanel v-else-if="active === 'databases'" :server-id="server.id" :permissions="permissions" />
          <DomainsPanel v-else-if="active === 'domains'" :server-id="server.id" :permissions="permissions" />

          <BackupsPanel v-else-if="active === 'backups'" :server-id="server.id" :status="server.status" :permissions="permissions" />

          <div v-else-if="active === 'networking'" class="space-y-6">
            <div><h2 class="text-2xl font-semibold">Ports</h2><p class="mt-2 text-sm text-ink-400">IP addresses and ports of this server.</p></div>
            <PortsPanel :server-id="server.id" :permissions="permissions" @changed="onAllocationsChanged" />
          </div>

          <AccessPanel v-else-if="active === 'users'" :server-id="server.id" :permissions="permissions" />


          <StartupPanel v-else-if="active === 'startup'" :server-id="server.id" :status="server.status" />

          <SchedulesPanel v-else-if="active === 'schedules'" :server-id="server.id" :permissions="permissions" />

          <DdosPanel v-else-if="active === 'ddos'" :server-id="server.id" :online="isOnline()" :rx="history.rx" :tx="history.tx" />

          <div v-else-if="active === 'settings'" class="max-w-3xl space-y-10">
            <div><h2 class="text-2xl font-semibold">Settings</h2><p class="mt-2 text-sm text-ink-400">Name, restarts, limits and everything that changes the server as a whole.</p></div>

            <section class="space-y-4">
              <h3 class="text-xs font-semibold uppercase tracking-wider text-ink-500">General</h3>
              <div class="rounded-xl border border-ink-700 bg-ink-900 p-4 sm:p-6">
                <h3 class="text-lg font-semibold">Server name</h3>
                <div class="mt-4 flex gap-3">
                  <input :value="nameDraft ?? server.name" aria-label="Server name" :disabled="!mayRename()" @input="nameDraft = ($event.target as HTMLInputElement).value; nameSaved = false" @keydown.enter.prevent="saveName()" class="w-full rounded-lg border border-ink-700 bg-ink-950 px-4 py-3 text-sm text-ink-100 disabled:opacity-60" />
                  <button class="shrink-0 rounded-lg bg-accent-500 px-5 py-2 text-sm font-medium text-ink-950 transition hover:bg-accent-400 disabled:cursor-not-allowed disabled:opacity-40" :disabled="!mayRename() || !nameChanged() || savingName" @click="saveName()">{{ savingName ? "Saving…" : "Save" }}</button>
                </div>
                <p v-if="nameError" class="mt-3 text-sm text-bad">{{ nameError }}</p>
                <p v-else-if="nameSaved" class="mt-3 text-sm text-ink-400">Saved.</p>
              </div>
              <CardBackgroundField v-if="mayRename()" :server-id="server.id" :state="server" :egg-name="server.egg_name" @saved="Object.assign(server, $event)" />
            </section>

            <section v-if="auth.state.user?.is_admin" class="space-y-4">
              <h3 class="text-xs font-semibold uppercase tracking-wider text-ink-500">Restarts and limits (admins only)</h3>
              <AutoRestartField :server-id="server.id" :mode="server.auto_restart" :delay="server.auto_restart_delay" :max-failures="server.auto_restart_max_failures" :due-at="server.restart_due_at" @saved="Object.assign(server, $event)" />
              <ResourcesField :server-id="server.id" :memory-mb="server.memory_mb" :cpus="server.cpus" :disk-mb="server.disk_mb" :running="server.status === 'running' || server.status === 'starting'" @saved="Object.assign(server, $event)" />
              <BackupLimitField :server-id="server.id" :limit="server.backup_limit" @saved="server.backup_limit = $event" />
            </section>

            <section v-if="mayTransfer() || mayReinstall() || permissions.includes('settings.delete')" class="space-y-4">
              <h3 class="text-xs font-semibold uppercase tracking-wider text-bad/80">Danger zone</h3>

              <NodeTransferPanel v-if="mayTransfer()" :server-id="server.id" :status="server.status" @started="server.status = 'transferring'" @finished="reloadPage()" />

              <div v-if="mayReinstall()" class="rounded-xl border border-ink-700 bg-ink-900 p-4 sm:p-6">
                <h3 class="text-lg font-semibold">{{ server.status === 'new' ? 'Install server' : 'Reinstall server' }}</h3>
                <p class="mt-2 text-sm text-ink-400">{{ server.status === 'new' ? 'Creates the container and runs the installation script.' : 'Replaces the container and runs the installation script again. This can overwrite files.' }}</p>
                <button class="mt-5 rounded-lg border border-bad/50 px-4 py-2 text-sm text-bad transition hover:bg-bad/10 disabled:cursor-not-allowed disabled:opacity-40" :disabled="!canReinstall()" @click="reinstall()">{{ reinstalling ? (server.status === 'new' ? "Installing…" : "Reinstalling…") : server.status === 'new' ? "Install server" : "Reinstall server" }}</button>
                <p v-if="!canReinstall() && !reinstalling" class="mt-3 text-xs text-ink-400">Stop the server before reinstalling.</p>
                <p v-if="reinstallError" class="mt-3 text-sm text-bad">{{ reinstallError }}</p>
                <details v-if="reinstallTechnical" class="mt-3 text-xs text-bad"><summary class="cursor-pointer select-none">Technical details (visible to admins only)</summary><pre class="mt-2 whitespace-pre-wrap break-all font-mono">{{ reinstallTechnical }}</pre></details>
              </div>

              <div v-if="permissions.includes('settings.delete')" class="rounded-xl border border-bad/40 bg-ink-900 p-4 sm:p-6">
                <h3 class="text-lg font-semibold text-bad">Delete server</h3>
                <p class="mt-2 text-sm text-ink-400">The server moves to the list of deleted servers on the start page and can be restored there for some days. After that its databases and settings are removed and its ports become free.</p>
                <label class="mt-5 block text-sm text-ink-400" for="delete-confirm">Type <span class="font-mono text-ink-100">{{ server.name }}</span> to confirm</label>
                <input id="delete-confirm" v-model="deleteConfirm" @keydown.enter.prevent="deleteServer()" autocomplete="off" spellcheck="false" class="mt-2 w-full rounded-lg border border-ink-700 bg-ink-950 px-4 py-3 text-sm text-ink-100" />
                <button class="mt-4 rounded-lg bg-bad px-4 py-2 text-sm font-medium text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40" :disabled="!canDelete()" @click="deleteServer()">{{ deleting ? "Deleting…" : "Delete server" }}</button>
                <p v-if="isOnline() || server.status === 'stopping'" class="mt-3 text-xs text-ink-400">Stop the server before deleting it.</p>
                <p v-if="deleteError" class="mt-3 text-sm text-bad">{{ deleteError }}</p>
              </div>
            </section>
          </div>

          <div v-else-if="active === 'activity'" class="space-y-6"><div><h2 class="text-2xl font-semibold">Timeline</h2><p class="mt-2 text-sm text-ink-400">Who did what on this server.</p></div><ActivityPanel :server-id="server.id" :permissions="permissions" /></div>
        </div>
      </main>
    </div>
    <div v-else-if="error" class="rounded-xl border border-ink-700 bg-ink-900 p-8 text-ink-400">{{ error }}</div>
    <div v-else class="space-y-3" aria-busy="true"><div class="skeleton h-12"></div><div class="skeleton h-24"></div><div class="skeleton h-72"></div></div>
  </AppLayout>
</template>
