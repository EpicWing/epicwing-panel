<script setup lang="ts">
import { computed, onMounted, ref } from "vue";

import { ApiError, api } from "../api/client";

interface NodeWeb {
  node_id: string;
  web_enabled: boolean;
  web_ipv4: string | null;
  web_ipv6: string | null;
  acme_email: string | null;
  acme_ca: string;
  proxy_status: string | null;
  proxy_message: string | null;
  proxy_version: string | null;
  proxy_last_sync_at: string | null;
  proxy_last_error: string | null;
  agent_supports_web: boolean;
  domains: number;
}

const props = defineProps<{ nodeId: string; connected: boolean }>();

const data = ref<NodeWeb | null>(null);
const form = ref({ enabled: false, ipv4: "", ipv6: "", email: "", ca: "staging" });
const loading = ref(true);
const busy = ref(false);
const error = ref("");
const notice = ref("");

const inputClass =
  "w-full rounded-md border border-ink-700 bg-ink-950 px-3 py-2 text-sm outline-none transition focus:border-accent-500";
const primaryClass =
  "rounded-lg bg-accent-500 px-4 py-2 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:opacity-60";
const ghostClass =
  "rounded-md border border-ink-700 px-3 py-1.5 text-sm text-ink-300 transition hover:border-accent-500 disabled:opacity-40";

const url = () => `/nodes/${props.nodeId}/web`;
const neverSetUp = computed(() => data.value !== null && !data.value.web_enabled && !data.value.web_ipv4);

function message(err: unknown): string {
  return err instanceof ApiError ? err.message : "Something went wrong.";
}

function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "Never";
}

function fill(web: NodeWeb) {
  data.value = web;
  const fresh = !web.web_enabled && !web.web_ipv4;
  form.value = {
    enabled: web.web_enabled,
    ipv4: web.web_ipv4 ?? "",
    ipv6: web.web_ipv6 ?? "",
    email: web.acme_email ?? "",
    // Staging first: its certificates are not trusted, but it has generous limits
    // while you check that DNS and the ports work.
    ca: fresh ? "staging" : web.acme_ca,
  };
}

async function load() {
  try {
    fill(await api<NodeWeb>(url()));
    error.value = "";
  } catch (err) {
    error.value = message(err);
  } finally {
    loading.value = false;
  }
}

async function save() {
  busy.value = true;
  notice.value = "";
  try {
    const web = await api<NodeWeb>(url(), {
      method: "PUT",
      body: {
        web_enabled: form.value.enabled,
        web_ipv4: form.value.ipv4.trim() || null,
        web_ipv6: form.value.ipv6.trim() || null,
        acme_email: form.value.email.trim() || null,
        acme_ca: form.value.ca,
      },
    });
    fill(web);
    error.value = "";
    notice.value = "Saved. The node gets the new set of domains in a moment.";
  } catch (err) {
    error.value = message(err);
  } finally {
    busy.value = false;
  }
}

async function sync() {
  busy.value = true;
  notice.value = "";
  try {
    fill(await api<NodeWeb>(`${url()}/sync`, { method: "POST" }));
    error.value = "";
    notice.value = "Sent to the node.";
  } catch (err) {
    error.value = message(err);
  } finally {
    busy.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div class="space-y-6">
    <div v-if="loading" class="skeleton h-48"></div>
    <template v-else>
      <p v-if="error" class="rounded-lg border border-bad/40 bg-bad/10 px-4 py-3 text-sm text-bad">{{ error }}</p>
      <p v-if="notice" class="rounded-lg border border-ok/40 bg-ok/10 px-4 py-3 text-sm text-ok">{{ notice }}</p>

      <p
        v-if="data && !data.agent_supports_web"
        class="rounded-lg border border-warn/40 bg-warn/10 px-4 py-3 text-sm text-warn"
      >
        The agent on this node is older than 0.4.0 and cannot run the web proxy yet. Update it first.
      </p>

      <form class="grid gap-4 rounded-lg border border-ink-700 bg-ink-900 p-5 sm:grid-cols-2" @submit.prevent="save">
        <div class="sm:col-span-2">
          <label class="flex items-center gap-3 text-sm">
            <input v-model="form.enabled" type="checkbox" class="h-4 w-4 accent-accent-500" />
            <span class="font-medium">Web hosting on this node</span>
          </label>
          <p class="mt-1.5 text-xs text-ink-400">
            Servers on this node can get their own domains with HTTPS. The node needs the ports
            80/tcp and 443/tcp free and open in its firewall, and the web section in its policy.json
            (the installer writes it).
          </p>
        </div>
        <div>
          <label for="webIpv4" class="mb-1.5 block text-sm text-ink-300">Public IPv4 address</label>
          <input id="webIpv4" v-model="form.ipv4" placeholder="203.0.113.10" spellcheck="false" :class="inputClass" />
          <p class="mt-1.5 text-xs text-ink-400">Domains must point to this address with an A record.</p>
        </div>
        <div>
          <label for="webIpv6" class="mb-1.5 block text-sm text-ink-300">Public IPv6 address (optional)</label>
          <input id="webIpv6" v-model="form.ipv6" placeholder="None" spellcheck="false" :class="inputClass" />
          <p class="mt-1.5 text-xs text-ink-400">Leave it empty if the node has no public IPv6. Domains must then have no AAAA record.</p>
        </div>
        <div>
          <label for="acmeEmail" class="mb-1.5 block text-sm text-ink-300">Email for Let's Encrypt (optional)</label>
          <input id="acmeEmail" v-model="form.email" type="email" placeholder="ops@example.com" :class="inputClass" />
          <p class="mt-1.5 text-xs text-ink-400">Let's Encrypt writes here when a certificate has a problem.</p>
        </div>
        <div>
          <label for="acmeCa" class="mb-1.5 block text-sm text-ink-300">Certificates</label>
          <select id="acmeCa" v-model="form.ca" :class="inputClass">
            <option value="staging">Staging (for testing, browsers show a warning)</option>
            <option value="production">Production (trusted certificates)</option>
          </select>
          <p class="mt-1.5 text-xs text-ink-400">
            Start with staging until the first domain works, then switch to production. The node
            reads this from its policy.json, so change it there too.
          </p>
        </div>
        <p v-if="neverSetUp" class="text-xs text-ink-400 sm:col-span-2">
          Staging is suggested for the first setup.
        </p>
        <div class="flex flex-wrap gap-3 sm:col-span-2">
          <button type="submit" :disabled="busy" :class="primaryClass">{{ busy ? "Saving…" : "Save" }}</button>
          <button
            v-if="data && (data.web_enabled || data.domains > 0)"
            type="button"
            :class="ghostClass"
            :disabled="busy || !connected"
            :title="connected ? '' : 'The node is offline.'"
            @click="sync"
          >
            Send domains now
          </button>
        </div>
      </form>

      <div v-if="data" class="grid gap-x-6 gap-y-5 rounded-lg border border-ink-700 bg-ink-900 p-5 sm:grid-cols-2 xl:grid-cols-4">
        <div>
          <p class="text-xs uppercase tracking-wider text-ink-400">Proxy</p>
          <p class="mt-1 text-sm">{{ data.proxy_message ?? "No report from the node yet." }}</p>
        </div>
        <div>
          <p class="text-xs uppercase tracking-wider text-ink-400">Domains</p>
          <p class="mt-1 text-sm">{{ data.domains }}</p>
        </div>
        <div>
          <p class="text-xs uppercase tracking-wider text-ink-400">Last sent</p>
          <p class="mt-1 text-sm">{{ formatDate(data.proxy_last_sync_at) }}</p>
        </div>
        <div>
          <p class="text-xs uppercase tracking-wider text-ink-400">Proxy image</p>
          <p class="mt-1 break-all font-mono text-xs text-ink-300">{{ data.proxy_version ?? "Unknown" }}</p>
        </div>
        <details v-if="data.proxy_last_error" class="text-xs text-bad sm:col-span-2 xl:col-span-4">
          <summary class="cursor-pointer select-none">Last message from the node</summary>
          <pre class="mt-2 whitespace-pre-wrap break-all font-mono">{{ data.proxy_last_error }}</pre>
        </details>
      </div>
    </template>
  </div>
</template>
