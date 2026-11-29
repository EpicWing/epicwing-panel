<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";

import { ApiError, api } from "../api/client";
import { type DeployTarget, ICONS, iconOf, kind } from "../lib/marketplace";

const props = defineProps<{ target: DeployTarget }>();
const emit = defineEmits<{ close: []; deployed: [name: string] }>();

interface EggVariable {
  env_variable: string;
  name: string;
  description: string;
  default_value: string;
  secret: boolean;
  rules: string;
}

interface EggData {
  docker_image: string;
  variables: EggVariable[];
}

interface NodeItem {
  id: string;
  name: string;
  location: string;
  status: string;
  ram_total_mb: number | null;
  disk_total_mb: number | null;
}

interface AllocationItem {
  id: string;
  ip: string;
  port: number;
  server_id: string | null;
}

const router = useRouter();

const loading = ref(true);
const busy = ref(false);
const error = ref("");
const egg = ref<EggData | null>(null);
const nodes = ref<NodeItem[]>([]);
const free = ref<AllocationItem[]>([]);
const portsLoading = ref(false);
const showSettings = ref(true);

const name = ref(props.target.name);
const nodeId = ref("");
const allocationId = ref("");
const memoryMb = ref(1024);
const cpus = ref(1);
const diskMb = ref(5120);
const installNow = ref(true);
const values = ref<Record<string, string>>({});

const inputClass =
  "w-full rounded-lg border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-ink-100 outline-none transition focus:border-accent-500";
const labelClass = "mb-1.5 block text-xs font-medium text-ink-400";

const required = computed(() =>
  new Set((egg.value?.variables ?? []).filter((v) => v.rules.split("|").includes("required")).map((v) => v.env_variable)),
);
const missing = computed(() => [...required.value].filter((env) => !(values.value[env] ?? "").trim()));
const ready = computed(
  () => !!name.value.trim() && !!nodeId.value && free.value.length > 0 && missing.value.length === 0 && !busy.value,
);

function message(cause: unknown): string {
  return cause instanceof ApiError ? cause.message : "The server could not be reached.";
}

async function loadPorts(): Promise<void> {
  free.value = [];
  allocationId.value = "";
  if (!nodeId.value) return;
  portsLoading.value = true;
  try {
    const rows = await api<AllocationItem[]>(`/nodes/${nodeId.value}/allocations`);
    free.value = rows.filter((row) => row.server_id === null).sort((a, b) => a.port - b.port);
    allocationId.value = free.value[0]?.id ?? "";
  } catch (cause) {
    error.value = message(cause);
  } finally {
    portsLoading.value = false;
  }
}

async function deploy(): Promise<void> {
  if (!ready.value) return;
  busy.value = true;
  error.value = "";
  try {
    const server = await api<{ id: string; name: string }>(
      `/marketplace/installed/${props.target.entryId}/deploy`,
      {
        method: "POST",
        body: {
          name: name.value.trim(),
          node_id: nodeId.value,
          allocation_id: allocationId.value || null,
          memory_mb: Number(memoryMb.value),
          cpus: Number(cpus.value),
          disk_mb: Number(diskMb.value),
          variables: values.value,
        },
      },
    );
    if (installNow.value) {
      // Same as creating a server by hand: the installation runs in the background.
      void api(`/servers/${server.id}/install`, { method: "POST" }).catch(() => undefined);
    }
    emit("deployed", server.name);
    void router.push(`/servers/${server.id}`);
  } catch (cause) {
    error.value = message(cause);
  } finally {
    busy.value = false;
  }
}

function close(): void {
  if (!busy.value) emit("close");
}

function onKey(event: KeyboardEvent): void {
  if (event.key === "Escape") close();
}

onMounted(async () => {
  document.addEventListener("keydown", onKey);
  try {
    const [eggData, nodeList] = await Promise.all([
      api<EggData>(`/eggs/${props.target.eggId}`),
      api<NodeItem[]>("/nodes"),
    ]);
    egg.value = eggData;
    values.value = Object.fromEntries(eggData.variables.map((v) => [v.env_variable, v.default_value]));
    nodes.value = nodeList;
    nodeId.value = (nodeList.find((n) => n.status === "online") ?? nodeList[0])?.id ?? "";
    await loadPorts();
  } catch (cause) {
    error.value = message(cause);
  } finally {
    loading.value = false;
  }
});

onBeforeUnmount(() => document.removeEventListener("keydown", onKey));
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" @mousedown.self="close">
      <form
        role="dialog"
        aria-modal="true"
        :aria-label="'Create a server from ' + target.name"
        class="flex max-h-[90vh] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-ink-700 bg-ink-900 shadow-2xl"
        @submit.prevent="deploy"
      >
        <div class="flex items-start gap-4 p-6 pb-4">
          <div class="kind-tile flex h-12 w-12 shrink-0 items-center justify-center rounded-xl" :class="kind(target.category).tone">
            <svg viewBox="0 0 24 24" class="h-6 w-6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path v-for="d in ICONS[iconOf(target)]" :key="d" :d="d" />
            </svg>
          </div>
          <div class="min-w-0 flex-1">
            <h2 class="truncate text-lg font-semibold text-ink-100">Create a server</h2>
            <p class="truncate text-sm text-ink-400">from {{ target.name }}</p>
          </div>
          <button type="button" class="rounded-md p-1 text-ink-400 transition hover:text-ink-100" aria-label="Close" :disabled="busy" @click="close">
            <svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
              <path v-for="d in ICONS.x" :key="d" :d="d" />
            </svg>
          </button>
        </div>

        <div class="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 pb-6">
          <div v-if="loading" class="space-y-3">
            <div v-for="n in 4" :key="n" class="skeleton h-10" />
          </div>

          <template v-else>
            <div>
              <label :class="labelClass" for="deploy-name">Name</label>
              <input id="deploy-name" v-model="name" :class="inputClass" maxlength="64" required />
            </div>

            <div class="grid gap-4 sm:grid-cols-2">
              <div>
                <label :class="labelClass" for="deploy-node">Node</label>
                <select id="deploy-node" v-model="nodeId" :class="inputClass" @change="loadPorts">
                  <option v-for="node in nodes" :key="node.id" :value="node.id" class="bg-ink-900">
                    {{ node.name }}{{ node.status === "online" ? "" : " (" + node.status + ")" }}
                  </option>
                </select>
              </div>
              <div>
                <label :class="labelClass" for="deploy-port">Port</label>
                <select id="deploy-port" v-model="allocationId" :class="inputClass" :disabled="portsLoading || !free.length">
                  <option v-for="row in free" :key="row.id" :value="row.id" class="bg-ink-900">{{ row.ip }}:{{ row.port }}</option>
                </select>
                <p v-if="!portsLoading && nodeId && !free.length" class="mt-1.5 text-xs text-warn">
                  This node has no free port. Add ports on the node page first.
                </p>
              </div>
            </div>
            <p v-if="!nodes.length" class="text-sm text-warn">There is no node yet. Add one under Nodes first.</p>

            <div class="grid grid-cols-3 gap-3">
              <div>
                <label :class="labelClass" for="deploy-ram">RAM (MB)</label>
                <input id="deploy-ram" v-model.number="memoryMb" type="number" min="0" step="128" :class="inputClass" />
              </div>
              <div>
                <label :class="labelClass" for="deploy-cpu">CPU cores</label>
                <input id="deploy-cpu" v-model.number="cpus" type="number" min="0" step="0.25" :class="inputClass" />
              </div>
              <div>
                <label :class="labelClass" for="deploy-disk">Disk (MB)</label>
                <input id="deploy-disk" v-model.number="diskMb" type="number" min="0" step="512" :class="inputClass" />
              </div>
            </div>
            <p class="-mt-3 text-xs text-ink-500">0 means no limit.</p>

            <div v-if="egg && egg.variables.length" class="rounded-xl border border-ink-700">
              <button
                type="button"
                class="flex w-full items-center justify-between px-4 py-3 text-left text-sm text-ink-200"
                @click="showSettings = !showSettings"
              >
                <span>Settings <span class="text-ink-500">· filled with the defaults of the template</span></span>
                <span class="text-xs text-ink-500">{{ showSettings ? "Hide" : "Show " + egg.variables.length }}</span>
              </button>
              <div v-if="showSettings" class="space-y-4 border-t border-ink-700 px-4 py-4">
                <div v-for="v in egg.variables" :key="v.env_variable">
                  <label :class="labelClass" :for="'deploy-var-' + v.env_variable">
                    {{ v.name }}<span v-if="required.has(v.env_variable)" class="text-ink-500"> · required</span>
                  </label>
                  <input
                    :id="'deploy-var-' + v.env_variable"
                    v-model="values[v.env_variable]"
                    :type="v.secret ? 'password' : 'text'"
                    :autocomplete="v.secret ? 'new-password' : 'off'"
                    :class="inputClass"
                  />
                  <p v-if="v.description" class="mt-1 text-xs text-ink-500">{{ v.description }}</p>
                </div>
              </div>
            </div>

            <label class="flex items-center gap-2 text-sm text-ink-300">
              <input v-model="installNow" type="checkbox" class="accent-accent-500" />
              Install right away
            </label>

            <p v-if="missing.length" class="text-xs text-ink-500">
              Still needed: {{ egg?.variables.filter((v) => missing.includes(v.env_variable)).map((v) => v.name).join(", ") }}
            </p>
          </template>

          <p v-if="error" class="rounded-lg border border-bad/30 bg-bad/10 px-4 py-2 text-sm text-bad">{{ error }}</p>
        </div>

        <div class="flex justify-end gap-2 border-t border-ink-700 px-6 py-4">
          <button
            type="button"
            class="rounded-lg border border-ink-700 px-5 py-2 text-sm text-ink-300 transition hover:bg-ink-800 disabled:opacity-40"
            :disabled="busy"
            @click="close"
          >
            Cancel
          </button>
          <button
            type="submit"
            class="rounded-lg bg-accent-500 px-6 py-2 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:opacity-40"
            :disabled="!ready"
          >
            <span v-if="busy" class="spinner mr-1.5" />{{ busy ? "Creating…" : "Create server" }}
          </button>
        </div>
      </form>
    </div>
  </Teleport>
</template>
