<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";

import { ApiError, api } from "../api/client";
import Modal from "./Modal.vue";

interface DeletedServer {
  id: string;
  name: string;
  node_name: string;
  egg_name: string;
  owner_email: string;
  deleted_at: string;
  purge_at: string;
}

const props = defineProps<{ showOwner?: boolean }>();
const emit = defineEmits<{ restored: [] }>();

const { t } = useI18n();
const servers = ref<DeletedServer[]>([]);
const working = ref("");
const error = ref("");
const purging = ref<DeletedServer | null>(null);

async function load(): Promise<void> {
  try {
    servers.value = await api<DeletedServer[]>("/deleted-servers");
  } catch {
    // The list is an extra. Without it the page works as before.
  }
}

function timeLeft(server: DeletedServer): string {
  const hours = Math.ceil((new Date(server.purge_at).getTime() - Date.now()) / 3_600_000);
  if (hours <= 0) return t("deletedServers.soon");
  if (hours <= 48) return t("deletedServers.hoursLeft", { n: hours });
  return t("deletedServers.daysLeft", { n: Math.floor(hours / 24) });
}

async function run(server: DeletedServer, path: string, method: string): Promise<boolean> {
  error.value = "";
  working.value = server.id;
  try {
    await api<void>(`/deleted-servers/${server.id}${path}`, { method });
    return true;
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : t("common.unreachable");
    return false;
  } finally {
    working.value = "";
    await load();
  }
}

async function restore(server: DeletedServer): Promise<void> {
  if (await run(server, "/restore", "POST")) emit("restored");
}

async function purge(): Promise<void> {
  const server = purging.value;
  purging.value = null;
  if (server) await run(server, "", "DELETE");
}

onMounted(load);
defineExpose({ load });
</script>

<template>
  <section v-if="servers.length > 0 || error" class="mt-8">
    <h2 class="text-lg font-semibold">{{ t("deletedServers.title") }}</h2>
    <p class="mt-1 text-sm text-ink-400">{{ t("deletedServers.body") }}</p>
    <p v-if="error" role="alert" class="mt-3 rounded-md border border-bad/40 bg-bad/10 px-3 py-2 text-sm text-bad">
      {{ error }}
    </p>
    <ul v-if="servers.length > 0" class="mt-4 divide-y divide-ink-700 rounded-lg border border-ink-700">
      <li v-for="server in servers" :key="server.id" class="flex flex-wrap items-center gap-3 px-4 py-3">
        <div class="min-w-0 flex-1 basis-52">
          <p class="truncate font-medium">{{ server.name }}</p>
          <p class="truncate text-xs text-ink-400">
            {{ server.egg_name }} · {{ server.node_name }}<template v-if="props.showOwner"> · {{ server.owner_email }}</template>
          </p>
        </div>
        <span class="text-sm text-ink-400">{{ timeLeft(server) }}</span>
        <div class="flex gap-2">
          <button
            class="min-h-11 rounded-md bg-accent-500 px-3 py-1.5 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:opacity-60 sm:min-h-0"
            :disabled="working !== ''"
            @click="restore(server)"
          >
            {{ t("deletedServers.restore") }}
          </button>
          <button
            class="min-h-11 rounded-md border border-bad/50 px-3 py-1.5 text-sm text-bad transition hover:bg-bad/10 disabled:opacity-40 sm:min-h-0"
            :disabled="working !== ''"
            @click="purging = server"
          >
            {{ t("deletedServers.purge") }}
          </button>
        </div>
      </li>
    </ul>

    <Modal
      :model-value="purging !== null"
      :title="t('deletedServers.purgeTitle', { name: purging?.name ?? '' })"
      @update:model-value="purging = null"
    >
      <p class="text-sm text-ink-300">{{ t("deletedServers.purgeBody") }}</p>
      <template #footer>
        <button class="rounded-md border border-ink-700 px-4 py-2 text-sm text-ink-300 hover:text-ink-100" @click="purging = null">
          {{ t("adminServers.cancel") }}
        </button>
        <button class="rounded-md bg-bad px-4 py-2 text-sm font-medium text-white hover:opacity-90" @click="purge">
          {{ t("deletedServers.purge") }}
        </button>
      </template>
    </Modal>
  </section>
</template>
