<script setup lang="ts">
import { computed, onMounted, ref } from "vue";

import { ApiError, api } from "../api/client";
import AppLayout from "../components/AppLayout.vue";
import Modal from "../components/Modal.vue";
import {
  ICON_CHOICES,
  ICONS,
  STATUS_LABELS,
  STATUS_TONES,
  SUBMIT_CATEGORIES,
  day,
  iconOf,
  kind,
} from "../lib/marketplace";

interface VersionRow {
  id: string;
  version: string;
  changelog: string;
  status: string;
  submitted_at: string;
  reviewed_at: string | null;
  review_note: string | null;
}

interface Submission {
  id: string;
  name: string;
  category: string;
  description: string;
  icon: string | null;
  status: string;
  trust: string;
  version: string;
  review_note: string | null;
  submitted_at: string;
  versions: VersionRow[];
}

const items = ref<Submission[]>([]);
const loading = ref(true);
const error = ref("");
const notice = ref("");

// One form for a new template and for a new version of an existing one.
const formOpen = ref(false);
const forEntry = ref<Submission | null>(null);
const busy = ref(false);
const formError = ref("");
const name = ref("");
const category = ref("bot");
const description = ref("");
const icon = ref<string | null>(null);
const version = ref("1.0.0");
const changelog = ref("");
const egg = ref<Record<string, unknown> | null>(null);
const eggName = ref("");
const rights = ref(false);

const inputClass =
  "w-full rounded-lg border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-ink-100 outline-none transition focus:border-accent-500";
const labelClass = "mb-1.5 block text-xs font-medium text-ink-400";

const waiting = (item: Submission) => item.versions.some((v) => v.status === "submitted" || v.status === "in_review");
const canSend = computed(
  () => !!egg.value && rights.value && !!version.value.trim() && (forEntry.value || name.value.trim().length >= 2),
);

function message(cause: unknown): string {
  return cause instanceof ApiError ? cause.message : "The server could not be reached.";
}

async function load(): Promise<void> {
  loading.value = true;
  try {
    items.value = await api<Submission[]>("/marketplace/submissions");
    error.value = "";
  } catch (cause) {
    error.value = message(cause);
  } finally {
    loading.value = false;
  }
}

// Suggests the next patch version, 1.2.3 -> 1.2.4.
function nextVersion(current: string): string {
  const match = /^(\d+)\.(\d+)\.(\d+)/.exec(current);
  return match ? `${match[1]}.${match[2]}.${Number(match[3]) + 1}` : "";
}

function openForm(entry: Submission | null): void {
  forEntry.value = entry;
  formError.value = "";
  name.value = "";
  category.value = "bot";
  description.value = "";
  icon.value = null;
  version.value = entry ? nextVersion(entry.versions[0]?.version ?? entry.version) : "1.0.0";
  changelog.value = "";
  egg.value = null;
  eggName.value = "";
  rights.value = false;
  formOpen.value = true;
}

async function pickEgg(event: Event): Promise<void> {
  const file = (event.target as HTMLInputElement).files?.[0];
  egg.value = null;
  eggName.value = "";
  formError.value = "";
  if (!file) return;
  if (file.size > 512 * 1024) {
    formError.value = "The egg file is too large (512 KB at most).";
    return;
  }
  try {
    const data = JSON.parse(await file.text());
    if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("not an object");
    egg.value = data;
    eggName.value = file.name;
    // Fill in what the egg already says, without overwriting what was typed.
    if (!forEntry.value) {
      if (!name.value && typeof data.name === "string") name.value = data.name.slice(0, 64);
      if (!description.value && typeof data.description === "string") description.value = data.description.slice(0, 255);
    }
  } catch {
    formError.value = "This file is not valid JSON. Use the egg export (.json).";
  }
}

async function send(): Promise<void> {
  if (!canSend.value || busy.value) return;
  busy.value = true;
  formError.value = "";
  try {
    if (forEntry.value) {
      await api(`/marketplace/submissions/${forEntry.value.id}/versions`, {
        method: "POST",
        body: { version: version.value.trim(), changelog: changelog.value, egg: egg.value },
      });
      notice.value = `Version ${version.value.trim()} of ${forEntry.value.name} was submitted. The team checks it before servers can use it.`;
    } else {
      await api("/marketplace/submissions", {
        method: "POST",
        body: {
          name: name.value.trim(),
          category: category.value,
          description: description.value.trim(),
          icon: icon.value,
          version: version.value.trim(),
          changelog: changelog.value,
          egg: egg.value,
        },
      });
      notice.value = `${name.value.trim()} was submitted. The team checks it before it shows up in the marketplace.`;
    }
    formOpen.value = false;
    await load();
  } catch (cause) {
    formError.value = message(cause);
  } finally {
    busy.value = false;
  }
}

async function withdraw(item: Submission, row: VersionRow): Promise<void> {
  if (!window.confirm(`Take back version ${row.version} of ${item.name}?`)) return;
  error.value = "";
  notice.value = "";
  try {
    await api(`/marketplace/submissions/${item.id}/versions/${row.id}`, { method: "DELETE" });
    await load();
  } catch (cause) {
    error.value = message(cause);
  }
}

onMounted(load);
</script>

<template>
  <AppLayout title="Templates" subtitle="Share a server template. The team checks every template before others can use it.">
    <div class="space-y-6">
      <p v-if="error" class="rounded-lg border border-bad/30 bg-bad/10 px-4 py-2.5 text-sm text-bad">{{ error }}</p>
      <p v-if="notice" class="rounded-lg border border-ok/30 bg-ok/10 px-4 py-2.5 text-sm text-ok">{{ notice }}</p>

      <div class="flex flex-wrap items-center justify-between gap-3">
        <p class="max-w-2xl text-sm text-ink-400">
          A template is an egg in Pterodactyl format: image, start command, settings and install script.
          You can export one under Nests &amp; Eggs or use an existing egg file.
        </p>
        <button
          class="rounded-lg bg-accent-500 px-4 py-2 text-sm font-semibold text-ink-950 transition hover:bg-accent-400"
          @click="openForm(null)"
        >
          Submit a template
        </button>
      </div>

      <div v-if="loading" class="space-y-2">
        <div v-for="n in 2" :key="n" class="skeleton h-20" />
      </div>

      <div v-else-if="!items.length" class="rounded-xl border border-dashed border-ink-700 px-6 py-14 text-center">
        <p class="text-ink-100">You have not submitted anything yet</p>
        <p class="mt-1 text-sm text-ink-400">Templates you submit show up here, with what the team said about them.</p>
      </div>

      <div v-else class="space-y-3">
        <article v-for="item in items" :key="item.id" class="rounded-xl border border-ink-700 bg-ink-900">
          <div class="flex items-center gap-4 px-5 py-4">
            <div class="kind-tile flex h-11 w-11 shrink-0 items-center justify-center rounded-xl" :class="kind(item.category).tone">
              <svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path v-for="d in ICONS[iconOf(item)]" :key="d" :d="d" />
              </svg>
            </div>
            <div class="min-w-0 flex-1">
              <h3 class="truncate font-semibold text-ink-100">{{ item.name }}</h3>
              <p class="truncate text-xs text-ink-400">
                {{ kind(item.category).label }} · <span class="font-mono">v{{ item.version }}</span>
                <template v-if="item.status === 'approved'"> · {{ item.trust === "verified" ? "Verified" : "Community" }}</template>
              </p>
            </div>
            <span class="shrink-0 rounded-md px-2 py-0.5 text-xs" :class="STATUS_TONES[item.status]">{{ STATUS_LABELS[item.status] ?? item.status }}</span>
            <button
              class="shrink-0 rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-ink-200 transition hover:border-ink-600 hover:text-ink-100 disabled:opacity-40"
              :disabled="waiting(item)"
              :title="waiting(item) ? 'A version is still waiting for review' : undefined"
              @click="openForm(item)"
            >
              New version
            </button>
          </div>
          <ul class="divide-y divide-ink-700 border-t border-ink-700 text-sm">
            <li v-for="row in item.versions" :key="row.id" class="flex flex-wrap items-start gap-x-4 gap-y-1 px-5 py-3">
              <span class="w-20 shrink-0 font-mono text-ink-200">{{ row.version }}</span>
              <span class="shrink-0 rounded-md px-2 py-0.5 text-xs" :class="STATUS_TONES[row.status]">{{ STATUS_LABELS[row.status] ?? row.status }}</span>
              <span class="min-w-0 flex-1 text-ink-400">
                <template v-if="row.review_note">{{ row.review_note }}</template>
                <template v-else-if="row.changelog">{{ row.changelog }}</template>
              </span>
              <span class="shrink-0 text-xs text-ink-500">{{ day(row.reviewed_at || row.submitted_at) }}</span>
              <button
                v-if="row.status === 'submitted'"
                class="shrink-0 text-xs text-ink-400 hover:text-bad"
                @click="withdraw(item, row)"
              >
                Take back
              </button>
            </li>
          </ul>
        </article>
      </div>
    </div>

    <Modal v-model="formOpen" :title="forEntry ? 'New version of ' + forEntry.name : 'Submit a template'" :dismissable="!busy">
      <form class="max-h-[70vh] space-y-4 overflow-y-auto pr-1" @submit.prevent="send">
        <div>
          <label :class="labelClass" for="submit-egg">Egg file (.json)</label>
          <input
            id="submit-egg"
            type="file"
            accept=".json,application/json"
            class="block w-full text-sm text-ink-300 file:mr-3 file:rounded-md file:border file:border-ink-700 file:bg-ink-800 file:px-3 file:py-1.5 file:text-sm file:text-ink-100"
            @change="pickEgg"
          />
          <p v-if="eggName" class="mt-1 text-xs text-ink-500">{{ eggName }}</p>
        </div>

        <template v-if="!forEntry">
          <div>
            <label :class="labelClass" for="submit-name">Name</label>
            <input id="submit-name" v-model="name" :class="inputClass" maxlength="64" />
            <p class="mt-1 text-xs text-ink-500">Letters, digits, spaces, dots, underscores and hyphens.</p>
          </div>
          <div>
            <label :class="labelClass" for="submit-category">Type</label>
            <select id="submit-category" v-model="category" :class="inputClass">
              <option v-for="c in SUBMIT_CATEGORIES" :key="c.value" :value="c.value" class="bg-ink-900">{{ c.label }}</option>
            </select>
          </div>
          <div>
            <label :class="labelClass" for="submit-description">Short description</label>
            <textarea id="submit-description" v-model="description" rows="2" maxlength="255" :class="inputClass" />
          </div>
          <div>
            <span :class="labelClass">Icon</span>
            <div class="flex flex-wrap gap-2">
              <button
                v-for="choice in ICON_CHOICES"
                :key="choice"
                type="button"
                class="flex h-10 w-10 items-center justify-center rounded-lg border transition"
                :class="(icon ?? kind(category).icon) === choice ? 'border-accent-500 text-accent-400' : 'border-ink-700 text-ink-400 hover:text-ink-100'"
                :aria-label="choice"
                :aria-pressed="(icon ?? kind(category).icon) === choice"
                @click="icon = choice"
              >
                <svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path v-for="d in ICONS[choice]" :key="d" :d="d" />
                </svg>
              </button>
            </div>
          </div>
        </template>

        <div class="grid gap-4 sm:grid-cols-[8rem_minmax(0,1fr)]">
          <div>
            <label :class="labelClass" for="submit-version">Version</label>
            <input id="submit-version" v-model="version" :class="inputClass" placeholder="1.0.0" maxlength="48" />
          </div>
          <div>
            <label :class="labelClass" for="submit-changelog">What changed</label>
            <input id="submit-changelog" v-model="changelog" :class="inputClass" maxlength="1000" :placeholder="forEntry ? 'For example: newer Node.js' : 'First version'" />
          </div>
        </div>

        <label class="flex items-start gap-2 text-sm text-ink-300">
          <input v-model="rights" type="checkbox" class="mt-0.5 accent-accent-500" />
          I made this template or may share it, and the install script only does what the server needs.
        </label>

        <p v-if="formError" class="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">{{ formError }}</p>

        <div class="flex justify-end gap-2 pt-2">
          <button type="button" class="rounded-lg border border-ink-700 px-4 py-2 text-sm text-ink-300 hover:bg-ink-800" :disabled="busy" @click="formOpen = false">
            Cancel
          </button>
          <button
            type="submit"
            class="rounded-lg bg-accent-500 px-5 py-2 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:opacity-40"
            :disabled="!canSend || busy"
          >
            {{ busy ? "Sending…" : "Send for review" }}
          </button>
        </div>
      </form>
    </Modal>
  </AppLayout>
</template>
