<script setup lang="ts">
import { onMounted, ref, watch } from "vue";

import { ApiError, api } from "../api/client";
import { ICONS, STATUS_LABELS, STATUS_TONES, day, iconOf, kind } from "../lib/marketplace";

interface Preview {
  docker_image: string;
  startup: string;
  stop_command: string;
  install_script: string;
  variables: { env_variable: string; name: string; default_value: string; secret: boolean }[];
  warnings: string[];
}

interface ReviewItem {
  id: string;
  entry_id: string;
  name: string;
  category: string;
  description: string;
  icon: string | null;
  trust: string;
  version: string;
  current_version: string | null;
  changelog: string;
  status: string;
  submitted_by: string;
  submitted_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  preview: Preview | null;
  problem: string | null;
}

const emit = defineEmits<{ changed: [open: number] }>();

const state = ref<"open" | "done">("open");
const items = ref<ReviewItem[]>([]);
const loading = ref(true);
const error = ref("");
const notice = ref("");
const openId = ref("");
const section = ref<"overview" | "variables" | "script">("overview");
const busy = ref(false);
const decision = ref<"" | "approve" | "reject">("");
const note = ref("");
const trust = ref<"community" | "verified">("community");

function message(cause: unknown): string {
  return cause instanceof ApiError ? cause.message : "The server could not be reached.";
}

async function load(): Promise<void> {
  loading.value = true;
  error.value = "";
  try {
    items.value = await api<ReviewItem[]>("/marketplace/reviews?state=" + state.value);
    if (state.value === "open") emit("changed", items.value.length);
  } catch (cause) {
    error.value = message(cause);
  } finally {
    loading.value = false;
  }
}

function toggle(item: ReviewItem): void {
  openId.value = openId.value === item.id ? "" : item.id;
  section.value = "overview";
  decision.value = "";
  note.value = "";
  trust.value = item.trust === "verified" ? "verified" : "community";
}

async function act(item: ReviewItem, path: "start" | "approve" | "reject"): Promise<void> {
  busy.value = true;
  error.value = "";
  notice.value = "";
  const body =
    path === "approve" ? { note: note.value, trust: trust.value } : path === "reject" ? { note: note.value } : undefined;
  try {
    const updated = await api<ReviewItem>(`/marketplace/reviews/${item.id}/${path}`, { method: "POST", body });
    if (path === "start") {
      items.value = items.value.map((i) => (i.id === item.id ? updated : i));
    } else {
      notice.value =
        path === "approve"
          ? `${item.name} ${item.version} is now public.`
          : `${item.name} ${item.version} was rejected. The reason is shown to the person who submitted it.`;
      openId.value = "";
      await load();
    }
  } catch (cause) {
    error.value = message(cause);
  } finally {
    busy.value = false;
  }
}

watch(state, () => {
  openId.value = "";
  void load();
});
onMounted(load);
</script>

<template>
  <section class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <p class="text-sm text-ink-400">
        Templates people submitted in the panel. Only approved ones are listed for everyone.
      </p>
      <div class="flex h-9 rounded-lg border border-ink-700 bg-ink-900 p-1 text-sm">
        <button
          v-for="item in ([{ value: 'open', label: 'Waiting' }, { value: 'done', label: 'Decided' }] as const)"
          :key="item.value"
          class="rounded-md px-3 transition"
          :class="state === item.value ? 'bg-ink-700 text-ink-100' : 'text-ink-400 hover:text-ink-100'"
          @click="state = item.value"
        >
          {{ item.label }}
        </button>
      </div>
    </div>

    <p v-if="error" class="rounded-lg border border-bad/30 bg-bad/10 px-4 py-2.5 text-sm text-bad">{{ error }}</p>
    <p v-if="notice" class="rounded-lg border border-ok/30 bg-ok/10 px-4 py-2.5 text-sm text-ok">{{ notice }}</p>

    <div v-if="loading" class="space-y-2">
      <div v-for="n in 3" :key="n" class="skeleton h-16" />
    </div>

    <div v-else-if="!items.length" class="rounded-xl border border-dashed border-ink-700 px-6 py-14 text-center">
      <p class="text-ink-100">{{ state === "open" ? "Nothing to review" : "No decisions yet" }}</p>
      <p class="mt-1 text-sm text-ink-400">
        {{ state === "open" ? "New submissions show up here." : "Approved and rejected versions show up here." }}
      </p>
    </div>

    <div v-else class="divide-y divide-ink-700 overflow-hidden rounded-xl border border-ink-700 bg-ink-900">
      <article v-for="item in items" :key="item.id">
        <button class="flex w-full items-center gap-4 px-5 py-4 text-left transition hover:bg-ink-800/50" @click="toggle(item)">
          <div class="kind-tile flex h-10 w-10 shrink-0 items-center justify-center rounded-xl" :class="kind(item.category).tone">
            <svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path v-for="d in ICONS[iconOf(item)]" :key="d" :d="d" />
            </svg>
          </div>
          <div class="min-w-0 flex-1">
            <p class="truncate font-semibold text-ink-100">
              {{ item.name }} <span class="font-mono text-sm font-normal text-ink-400">{{ item.version }}</span>
            </p>
            <p class="truncate text-xs text-ink-400">
              {{ kind(item.category).label }}
              · {{ item.current_version ? "update from " + item.current_version : "new template" }}
              · by {{ item.submitted_by }} · {{ day(item.submitted_at) }}
            </p>
          </div>
          <span class="shrink-0 rounded-md px-2 py-0.5 text-xs" :class="STATUS_TONES[item.status]">{{ STATUS_LABELS[item.status] ?? item.status }}</span>
        </button>

        <div v-if="openId === item.id" class="space-y-4 border-t border-ink-700 bg-ink-950/40 px-5 py-5">
          <nav class="flex gap-5 border-b border-ink-700 text-sm">
            <button
              v-for="tab in ([
                { value: 'overview', label: 'Overview' },
                { value: 'variables', label: 'Variables' },
                { value: 'script', label: 'Install script' },
              ] as const)"
              :key="tab.value"
              class="-mb-px border-b-2 pb-2 transition"
              :class="section === tab.value ? 'border-accent-500 text-ink-100' : 'border-transparent text-ink-400 hover:text-ink-200'"
              @click="section = tab.value"
            >
              {{ tab.label }}
            </button>
          </nav>

          <p v-if="item.problem" class="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">
            The egg cannot be read: {{ item.problem }}
          </p>

          <div v-if="section === 'overview'" class="space-y-4 text-sm">
            <p class="leading-6 text-ink-300">{{ item.description || "No description." }}</p>
            <div v-if="item.changelog">
              <p class="text-[11px] uppercase tracking-wider text-ink-500">What changed</p>
              <p class="mt-1 whitespace-pre-line text-ink-300">{{ item.changelog }}</p>
            </div>
            <template v-if="item.preview">
              <p v-for="w in item.preview.warnings" :key="w" class="rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">{{ w }}</p>
              <div>
                <p class="text-[11px] uppercase tracking-wider text-ink-500">Docker image</p>
                <pre class="mt-1 overflow-x-auto rounded-lg bg-ink-950 px-3 py-2 font-mono text-xs text-ink-200">{{ item.preview.docker_image }}</pre>
              </div>
              <div>
                <p class="text-[11px] uppercase tracking-wider text-ink-500">Startup command</p>
                <pre class="mt-1 overflow-x-auto whitespace-pre-wrap break-all rounded-lg bg-ink-950 px-3 py-2 font-mono text-xs text-ink-200">{{ item.preview.startup || "(image default)" }}</pre>
              </div>
            </template>
            <p v-if="item.review_note" class="text-ink-400">
              Note: <span class="text-ink-200">{{ item.review_note }}</span>
              <template v-if="item.reviewed_by"> · {{ item.reviewed_by }}</template>
            </p>
          </div>

          <div v-else-if="section === 'variables'" class="divide-y divide-ink-700 overflow-hidden rounded-xl border border-ink-700">
            <div v-for="v in item.preview?.variables ?? []" :key="v.env_variable" class="flex items-center gap-3 px-4 py-2.5">
              <div class="min-w-0 flex-1">
                <p class="truncate text-sm text-ink-100">{{ v.name }}</p>
                <p class="truncate font-mono text-xs text-accent-300">{{ v.env_variable }}</p>
              </div>
              <span v-if="v.secret" class="shrink-0 rounded-md bg-ink-800 px-2 py-0.5 text-[11px] text-ink-300">Secret</span>
              <span v-else class="max-w-[40%] shrink-0 truncate font-mono text-xs text-ink-400">{{ v.default_value || "—" }}</span>
            </div>
            <p v-if="!item.preview?.variables.length" class="px-4 py-3 text-sm text-ink-500">No variables.</p>
          </div>

          <pre
            v-else
            class="max-h-[50vh] overflow-auto rounded-xl border border-ink-700 bg-ink-950 p-4 font-mono text-xs leading-5 text-ink-200"
          >{{ item.preview?.install_script || "(none)" }}</pre>

          <div v-if="state === 'open'" class="space-y-3 border-t border-ink-700 pt-4">
            <div v-if="decision" class="space-y-3">
              <div v-if="decision === 'approve'" class="flex flex-wrap items-center gap-4 text-sm text-ink-300">
                <span class="text-xs text-ink-500">Trust level</span>
                <label class="flex items-center gap-1.5"><input v-model="trust" type="radio" value="community" class="accent-accent-500" /> Community</label>
                <label class="flex items-center gap-1.5"><input v-model="trust" type="radio" value="verified" class="accent-accent-500" /> Verified</label>
              </div>
              <textarea
                v-model="note"
                rows="2"
                maxlength="500"
                :placeholder="decision === 'reject' ? 'Why is it rejected? The person who submitted it sees this.' : 'Note for the person who submitted it (optional)'"
                class="w-full rounded-lg border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-ink-100 outline-none placeholder:text-ink-500 focus:border-accent-500"
              />
              <div class="flex justify-end gap-2">
                <button class="rounded-lg border border-ink-700 px-4 py-1.5 text-sm text-ink-300 hover:bg-ink-800" :disabled="busy" @click="decision = ''">Back</button>
                <button
                  v-if="decision === 'approve'"
                  class="rounded-lg bg-accent-500 px-4 py-1.5 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:opacity-40"
                  :disabled="busy || !!item.problem"
                  @click="act(item, 'approve')"
                >
                  Approve and publish
                </button>
                <button
                  v-else
                  class="rounded-lg border border-bad/50 px-4 py-1.5 text-sm text-bad transition hover:bg-bad/10 disabled:opacity-40"
                  :disabled="busy || note.trim().length < 3"
                  @click="act(item, 'reject')"
                >
                  Reject
                </button>
              </div>
            </div>
            <div v-else class="flex flex-wrap justify-end gap-2">
              <button
                v-if="item.status === 'submitted'"
                class="rounded-lg border border-ink-700 px-4 py-1.5 text-sm text-ink-200 transition hover:bg-ink-800 disabled:opacity-40"
                :disabled="busy"
                @click="act(item, 'start')"
              >
                I'm checking this
              </button>
              <button
                class="rounded-lg border border-ink-700 px-4 py-1.5 text-sm text-ink-300 transition hover:border-bad/50 hover:text-bad disabled:opacity-40"
                :disabled="busy"
                @click="decision = 'reject'"
              >
                Reject…
              </button>
              <button
                class="rounded-lg bg-accent-500 px-4 py-1.5 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:opacity-40"
                :disabled="busy || !!item.problem"
                @click="decision = 'approve'"
              >
                Approve…
              </button>
            </div>
          </div>
        </div>
      </article>
    </div>
  </section>
</template>
