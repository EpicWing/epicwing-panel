<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";

import { ApiError, api } from "../api/client";
import { whenVisible } from "../lib/visible";
import Modal from "./Modal.vue";

interface MoveItem {
  server_id: string;
  name: string;
  state: string;
  error: string | null;
  note: string | null;
  step: string | null;
  progress: number | null;
}

interface MoveList {
  node_name: string;
  running: boolean;
  cancelled: boolean;
  items: MoveItem[];
}

interface Target {
  id: string;
  name: string;
  status: string;
}

const props = defineProps<{ selected: { id: string; name: string; status: string }[] }>();
const emit = defineEmits<{ started: []; changed: [] }>();

const { t } = useI18n();
const list = ref<MoveList | null>(null);
const hidden = ref(false);
const open = ref(false);
const targets = ref<Target[]>([]);
const nodeId = ref("");
const stopRunning = ref(true);
const dropBackups = ref(false);
const busy = ref(false);
const error = ref("");
let timer: number | undefined;

const online = computed(
  () => props.selected.filter((s) => s.status === "running" || s.status === "starting").length,
);
const finished = computed(
  () => list.value?.items.filter((i) => ["done", "failed", "cancelled"].includes(i.state)).length ?? 0,
);

const colors: Record<string, string> = {
  done: "text-ok",
  failed: "text-bad",
  moving: "text-warn",
  stopping: "text-warn",
  starting: "text-warn",
};

function message(cause: unknown): string {
  return cause instanceof ApiError ? cause.message : t("common.unreachable");
}

function stateText(item: MoveItem): string {
  if (item.state === "moving" && item.step && item.step !== "done" && item.step !== "failed") {
    const step = t(`moveServers.step.${item.step}`);
    return item.progress === null ? step : `${step} ${item.progress}%`;
  }
  return t(`moveServers.state.${item.state}`);
}

async function load(): Promise<void> {
  try {
    const before = list.value?.running;
    list.value = await api<MoveList | null>("/server-moves");
    if (before && !list.value?.running) emit("changed");
  } catch {
    // The last state stays on screen.
  }
}

async function show(): Promise<void> {
  error.value = "";
  try {
    targets.value = await api<Target[]>("/server-moves/targets");
  } catch (cause) {
    error.value = message(cause);
  }
  nodeId.value = "";
  stopRunning.value = true;
  dropBackups.value = false;
  open.value = true;
}

async function start(): Promise<void> {
  busy.value = true;
  error.value = "";
  try {
    list.value = await api<MoveList>("/server-moves", {
      method: "POST",
      body: {
        server_ids: props.selected.map((s) => s.id),
        node_id: nodeId.value,
        stop_running: stopRunning.value,
        delete_local_backups: dropBackups.value,
      },
    });
    hidden.value = false;
    open.value = false;
    emit("started");
  } catch (cause) {
    error.value = message(cause);
  } finally {
    busy.value = false;
  }
}

async function cancel(): Promise<void> {
  try {
    list.value = await api<MoveList>("/server-moves/cancel", { method: "POST" });
  } catch {
    await load();
  }
}

onMounted(() => {
  void load();
  // Only a running list changes on its own.
  timer = window.setInterval(
    whenVisible(() => (list.value?.running ? load() : Promise.resolve())),
    2000,
  );
});
onBeforeUnmount(() => window.clearInterval(timer));
defineExpose({ show });
</script>

<template>
  <section v-if="list && !hidden" class="mb-6 rounded-lg border border-ink-700 bg-ink-900 p-4" aria-live="polite">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <h2 class="font-semibold">
        {{ t(list.running ? "moveServers.running" : "moveServers.finished", { node: list.node_name, done: finished, total: list.items.length }) }}
      </h2>
      <button
        v-if="list.running"
        class="rounded-md border border-ink-700 px-3 py-1.5 text-xs text-ink-300 transition hover:text-ink-100 disabled:opacity-40"
        :disabled="list.cancelled"
        @click="cancel"
      >
        {{ list.cancelled ? t("moveServers.cancelling") : t("moveServers.cancel") }}
      </button>
      <button v-else class="rounded-md border border-ink-700 px-3 py-1.5 text-xs text-ink-300 transition hover:text-ink-100" @click="hidden = true">
        {{ t("moveServers.hide") }}
      </button>
    </div>
    <ul class="mt-3 space-y-2">
      <li v-for="item in list.items" :key="item.server_id" class="text-sm">
        <div class="flex items-baseline justify-between gap-4">
          <span class="min-w-0 truncate">{{ item.name }}</span>
          <span class="shrink-0" :class="colors[item.state] ?? 'text-ink-400'">{{ stateText(item) }}</span>
        </div>
        <p v-if="item.error" class="text-xs text-bad">{{ item.error }}</p>
        <p v-if="item.note" class="text-xs text-warn">{{ item.note }}</p>
      </li>
    </ul>
  </section>

  <Modal v-model="open" :title="t('moveServers.title', { n: props.selected.length })">
    <p class="text-sm text-ink-400">{{ t("moveServers.body") }}</p>
    <label for="move-node" class="mb-1.5 mt-4 block text-sm text-ink-300">{{ t("moveServers.node") }}</label>
    <select id="move-node" v-model="nodeId" class="w-full rounded-md border border-ink-700 bg-ink-950 px-3 py-2 text-sm outline-none focus:border-accent-500">
      <option value="" disabled>{{ t("moveServers.choose") }}</option>
      <option v-for="node in targets" :key="node.id" :value="node.id">{{ node.name }}</option>
    </select>
    <label v-if="online > 0" class="mt-4 flex items-start gap-2 text-sm text-ink-300">
      <input v-model="stopRunning" type="checkbox" class="mt-0.5 h-4 w-4 accent-accent-500" />
      {{ t("moveServers.stopRunning", { n: online }) }}
    </label>
    <label class="mt-3 flex items-start gap-2 text-sm text-ink-300">
      <input v-model="dropBackups" type="checkbox" class="mt-0.5 h-4 w-4 accent-accent-500" />
      {{ t("moveServers.dropBackups") }}
    </label>
    <p v-if="error" role="alert" class="mt-4 text-sm text-bad">{{ error }}</p>
    <template #footer>
      <button class="rounded-md border border-ink-700 px-4 py-2 text-sm text-ink-300 hover:text-ink-100" @click="open = false">
        {{ t("adminServers.cancel") }}
      </button>
      <button
        class="rounded-md bg-accent-500 px-4 py-2 text-sm font-semibold text-ink-950 hover:bg-accent-400 disabled:opacity-60"
        :disabled="busy || !nodeId || props.selected.length === 0"
        @click="start"
      >
        {{ t("moveServers.start") }}
      </button>
    </template>
  </Modal>
</template>
