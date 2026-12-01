<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";

import { ApiError, api } from "../api/client";
import { daysLeft, dnsMessage, statusHint, statusLabel } from "../lib/domains";
import type { DnsCheck } from "../lib/domains";

interface Domain {
  id: string;
  domain: string;
  display_name: string;
  target_port: number;
  status: string;
  reason: string | null;
  verified_at: string | null;
  cert_not_after: string | null;
  last_checked_at: string | null;
  created_at: string;
  technical: string | null;
  restart_required?: boolean;
}

interface Listing {
  limit: number;
  ipv4: string | null;
  ipv6: string | null;
  web_available: boolean;
  items: Domain[];
}

interface CheckResult extends DnsCheck {
  message: string;
  domain: Domain;
}

const props = defineProps<{ serverId: string; permissions: string[] }>();

const rows = ref<Domain[]>([]);
const limit = ref(0);
const ipv4 = ref<string | null>(null);
const ipv6 = ref<string | null>(null);
const available = ref(false);
const loading = ref(true);
const error = ref("");
const notice = ref("");
const restartNeeded = ref(false);
const busy = ref(false);
const checking = ref("");
const showForm = ref(false);
const formError = ref("");
const form = ref({ domain: "", port: "" });
// Result of the last check per domain id.
const checks = ref<Record<string, string>>({});
let timer: ReturnType<typeof setInterval> | undefined;

const base = () => `/servers/${props.serverId}/domains`;
const manage = computed(() => props.permissions.length === 0 || props.permissions.includes("domains.manage"));
const full = computed(() => limit.value > 0 && rows.value.length >= limit.value);
const waiting = computed(() => rows.value.some((r) => r.status === "pending_dns" || r.status === "pending_cert"));

const inputClass =
  "mt-1 w-full rounded-md border border-ink-700 bg-ink-950 px-3 py-2 text-sm outline-none transition focus:border-accent-500";
const primaryClass =
  "rounded-lg bg-accent-500 px-4 py-2 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:opacity-60";
const ghostClass =
  "rounded-md border border-ink-700 px-3 py-1.5 text-xs text-ink-300 transition hover:border-accent-500 disabled:opacity-40";
const dangerClass =
  "rounded-md border border-bad/50 px-3 py-1.5 text-xs text-bad transition hover:bg-bad/10 disabled:opacity-40";

const badgeClass: Record<string, string> = {
  active: "border-ok/40 text-ok",
  pending_dns: "border-warn/40 text-warn",
  pending_cert: "border-accent-500/40 text-accent-400",
  error: "border-bad/50 text-bad",
  disabled: "border-ink-700 text-ink-400",
};

function message(err: unknown): string {
  return err instanceof ApiError ? err.message : "Something went wrong.";
}

function formatDate(value: string): string {
  return new Date(value).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function expiry(row: Domain): string {
  if (!row.cert_not_after) return "";
  const days = daysLeft(row.cert_not_after);
  if (days < 0) return `Certificate expired on ${formatDate(row.cert_not_after)}`;
  return `Certificate valid until ${formatDate(row.cert_not_after)} (${days} days)`;
}

function replace(row: Domain) {
  rows.value = rows.value.map((entry) => (entry.id === row.id ? row : entry));
}

async function load() {
  try {
    const data = await api<Listing>(base());
    rows.value = data.items;
    limit.value = data.limit;
    ipv4.value = data.ipv4;
    ipv6.value = data.ipv6;
    available.value = data.web_available;
    error.value = "";
  } catch (err) {
    error.value = message(err);
  } finally {
    loading.value = false;
  }
}

function openForm() {
  form.value = { domain: "", port: "" };
  formError.value = "";
  showForm.value = true;
}

async function create() {
  const port = form.value.port.trim();
  if (port && !/^\d+$/.test(port)) {
    formError.value = "The port must be a number.";
    return;
  }
  busy.value = true;
  formError.value = "";
  try {
    const body: Record<string, unknown> = { domain: form.value.domain.trim() };
    if (port) body.target_port = Number(port);
    const row = await api<Domain>(base(), { method: "POST", body });
    rows.value.push(row);
    showForm.value = false;
    error.value = "";
    if (row.restart_required) restartNeeded.value = true;
    notice.value =
      row.status === "pending_dns"
        ? `${row.display_name} was added. Now set up its DNS record as shown below.`
        : `${row.display_name} was added. The certificate is requested now.`;
  } catch (err) {
    formError.value = message(err);
  } finally {
    busy.value = false;
  }
}

async function check(row: Domain) {
  checking.value = row.id;
  try {
    const result = await api<CheckResult>(`${base()}/${row.id}/check`, { method: "POST" });
    replace(result.domain);
    checks.value = { ...checks.value, [row.id]: dnsMessage(result, ipv4.value, ipv6.value) };
    error.value = "";
  } catch (err) {
    error.value = message(err);
  } finally {
    checking.value = "";
  }
}

async function remove(row: Domain) {
  if (!window.confirm(`Remove ${row.display_name}? The site is no longer reachable under this domain.`)) return;
  busy.value = true;
  try {
    await api(`${base()}/${row.id}`, { method: "DELETE" });
    rows.value = rows.value.filter((entry) => entry.id !== row.id);
    error.value = "";
    notice.value = `${row.display_name} was removed.`;
  } catch (err) {
    error.value = message(err);
  } finally {
    busy.value = false;
  }
}

onMounted(async () => {
  await load();
  // While a domain waits for DNS or its certificate, refresh now and then.
  timer = setInterval(() => {
    if (waiting.value && !busy.value && !checking.value) void load();
  }, 30_000);
});

onUnmounted(() => {
  if (timer) clearInterval(timer);
});
</script>

<template>
  <div class="space-y-6">
    <div class="flex items-start justify-between gap-4">
      <div>
        <h2 class="text-2xl font-semibold">Domains</h2>
        <p class="mt-2 text-sm text-ink-400">
          Reach this server under your own domain with HTTPS. The certificate is set up and renewed for you.
        </p>
      </div>
      <div class="flex shrink-0 items-center gap-4">
        <span v-if="available" class="text-sm text-ink-400">{{ rows.length }} / {{ limit }} domains</span>
        <button v-if="manage && available" :class="primaryClass" :disabled="full || busy" @click="openForm">
          Add domain
        </button>
      </div>
    </div>

    <p v-if="error" class="rounded-lg border border-bad/40 bg-bad/10 px-4 py-3 text-sm text-bad">{{ error }}</p>
    <p v-if="notice" class="rounded-lg border border-ok/40 bg-ok/10 px-4 py-3 text-sm text-ok">{{ notice }}</p>
    <div
      v-if="restartNeeded"
      class="rounded-lg border border-warn/40 bg-warn/10 px-4 py-3 text-sm text-warn"
    >
      Restart the server once so that the domain works. The server is now reached through the
      web proxy, and that only takes effect with the next start.
    </div>

    <div v-if="loading" class="skeleton h-32"></div>

    <div
      v-else-if="!available"
      class="rounded-xl border border-ink-700 bg-ink-900 p-6 text-sm text-ink-400"
    >
      Web hosting is not available on the node of this server. An administrator can turn it on in
      the node settings.
    </div>

    <template v-else>
      <div class="rounded-xl border border-ink-700 bg-ink-900 p-4 sm:p-6">
        <h3 class="text-lg font-semibold">Set up DNS</h3>
        <p class="mt-2 text-sm text-ink-300">
          Add an A record that points to <span class="select-all font-mono text-ink-100">{{ ipv4 }}</span>.
          <template v-if="ipv6">
            For IPv6 you can also add an AAAA record that points to
            <span class="select-all font-mono text-ink-100">{{ ipv6 }}</span>.
          </template>
          <template v-else>
            Do not add an AAAA record, this server has no IPv6 address.
          </template>
        </p>
        <p class="mt-3 text-sm text-ink-400">
          The domain must point to this address directly. Do not route it through a proxy such as
          Cloudflare: in Cloudflare the cloud next to the record has to be grey (DNS only), not
          orange. Changes to DNS can take a few minutes to show up.
        </p>
      </div>

      <form
        v-if="showForm"
        class="rounded-xl border border-ink-700 bg-ink-900 p-4 sm:p-6"
        @submit.prevent="create"
      >
        <h3 class="text-lg font-semibold">Add domain</h3>
        <div class="mt-4 grid gap-4 sm:grid-cols-3">
          <label class="block text-sm text-ink-400 sm:col-span-2">
            Domain
            <input
              v-model="form.domain"
              required
              maxlength="253"
              placeholder="www.example.com"
              autocomplete="off"
              spellcheck="false"
              :class="inputClass"
            />
          </label>
          <label class="block text-sm text-ink-400">
            Port in the server (optional)
            <input v-model="form.port" inputmode="numeric" placeholder="Automatic" :class="inputClass" />
          </label>
        </div>
        <p class="mt-2 text-xs text-ink-400">
          Enter the name only, without http:// or a path. Leave the port empty to use the port the
          server listens on.
        </p>
        <p v-if="formError" class="mt-3 text-sm text-bad">{{ formError }}</p>
        <div class="mt-4 flex gap-3">
          <button type="submit" :class="primaryClass" :disabled="busy || !form.domain.trim()">
            {{ busy ? "Adding…" : "Add domain" }}
          </button>
          <button type="button" :class="ghostClass" @click="showForm = false">Cancel</button>
        </div>
      </form>

      <div v-if="rows.length === 0" class="rounded-xl border border-ink-700 bg-ink-900 p-6 text-sm text-ink-400">
        No domains yet.
      </div>

      <ul v-else class="space-y-3">
        <li
          v-for="row in rows"
          :key="row.id"
          class="rounded-xl border border-ink-700 bg-ink-900 p-4 sm:p-5"
        >
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <a
                  v-if="row.status === 'active'"
                  :href="`https://${row.domain}`"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="break-all font-mono text-sm text-ink-100 underline decoration-ink-600 hover:decoration-ink-100"
                >{{ row.display_name }}</a>
                <span v-else class="break-all font-mono text-sm text-ink-100">{{ row.display_name }}</span>
                <span
                  class="rounded-full border px-2 py-0.5 text-xs"
                  :class="badgeClass[row.status] ?? 'border-ink-700 text-ink-400'"
                >{{ statusLabel(row.status) }}</span>
              </div>
              <p v-if="row.display_name !== row.domain" class="mt-1 font-mono text-xs text-ink-400">
                {{ row.domain }}
              </p>
              <p class="mt-2 text-sm text-ink-400">{{ row.reason ?? statusHint(row.status) }}</p>
              <p v-if="checks[row.id]" class="mt-2 text-sm text-ink-300">{{ checks[row.id] }}</p>
              <p class="mt-2 text-xs text-ink-400">
                Port {{ row.target_port }}<template v-if="row.cert_not_after"> · {{ expiry(row) }}</template>
              </p>
              <details v-if="row.technical" class="mt-2 text-xs text-bad">
                <summary class="cursor-pointer select-none">Technical details (visible to admins only)</summary>
                <pre class="mt-2 whitespace-pre-wrap break-all font-mono">{{ row.technical }}</pre>
              </details>
            </div>
            <div v-if="manage" class="flex shrink-0 gap-2">
              <button
                v-if="row.status === 'pending_dns'"
                :class="ghostClass"
                :disabled="checking === row.id"
                @click="check(row)"
              >
                {{ checking === row.id ? "Checking…" : "Check DNS" }}
              </button>
              <button :class="dangerClass" :disabled="busy" @click="remove(row)">Remove</button>
            </div>
          </div>
        </li>
      </ul>
    </template>
  </div>
</template>
