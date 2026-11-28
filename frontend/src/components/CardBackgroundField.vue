<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";

import { ApiError, api, apiUpload } from "../api/client";

type Mode = "auto" | "preset" | "upload" | "default";

export interface CardBackgroundState {
  card_background_mode: Mode;
  card_background_key: string | null;
  card_background_has_image: boolean;
  card_background_url: string;
  card_background_source: string;
}

interface Preset {
  key: string;
  label: string;
  url: string;
  is_default: boolean;
}

const props = defineProps<{ serverId: string; state: CardBackgroundState; eggName?: string }>();
const emit = defineEmits<{ (e: "saved", value: CardBackgroundState): void }>();

const MAX_BYTES = 8 * 1024 * 1024;
const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: "auto", label: "Automatic", hint: "Uses the picture set for the egg, otherwise the standard one." },
  { value: "preset", label: "EpicWing preset", hint: "Pick one of the bundled pictures." },
  { value: "upload", label: "Own image", hint: "PNG, JPEG or WebP up to 8 MB. It is resized for the card." },
  { value: "default", label: "Standard", hint: "The neutral EpicWing background." },
];

const presets = ref<Preset[]>([]);
const mode = ref<Mode>(props.state.card_background_mode);
const presetKey = ref<string | null>(props.state.card_background_key);
const busy = ref(false);
const error = ref("");
const done = ref(false);
const fileInput = ref<HTMLInputElement | null>(null);

watch(
  () => [props.state.card_background_mode, props.state.card_background_key] as const,
  ([m, k]) => {
    mode.value = m;
    presetKey.value = k;
  },
);

onMounted(async () => {
  try {
    presets.value = await api<Preset[]>("/card-backgrounds");
  } catch {
    // Without the list only the preset option is missing its pictures.
  }
});

// What the card would show with the current choice, before saving.
const preview = computed(() => {
  if (mode.value === "preset") return presets.value.find((p) => p.key === presetKey.value)?.url ?? "";
  if (mode.value === "default") return presets.value.find((p) => p.is_default)?.url ?? "";
  if (mode.value === "upload" && !props.state.card_background_has_image) return "";
  if (mode.value === props.state.card_background_mode) return props.state.card_background_url;
  return "";
});

const changed = computed(
  () =>
    mode.value !== props.state.card_background_mode ||
    (mode.value === "preset" && presetKey.value !== props.state.card_background_key),
);

async function refresh(): Promise<void> {
  const server = await api<CardBackgroundState>(`/servers/${props.serverId}`);
  emit("saved", {
    card_background_mode: server.card_background_mode,
    card_background_key: server.card_background_key,
    card_background_has_image: server.card_background_has_image,
    card_background_url: server.card_background_url,
    card_background_source: server.card_background_source,
  });
}

function fail(e: unknown): void {
  error.value = e instanceof ApiError ? e.message : "Could not reach the server.";
}

async function save(): Promise<void> {
  error.value = "";
  done.value = false;
  if (mode.value === "preset" && !presetKey.value) {
    error.value = "Pick a picture first.";
    return;
  }
  if (mode.value === "upload" && !props.state.card_background_has_image) {
    fileInput.value?.click();
    return;
  }
  busy.value = true;
  const body: Record<string, string> = { card_background_mode: mode.value };
  if (mode.value === "preset" && presetKey.value) body.card_background_key = presetKey.value;
  try {
    await api(`/servers/${props.serverId}`, { method: "PATCH", body });
    await refresh();
    done.value = true;
  } catch (e) {
    fail(e);
  } finally {
    busy.value = false;
  }
}

async function upload(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  error.value = "";
  done.value = false;
  if (file.size > MAX_BYTES) {
    error.value = "The image must not exceed 8 MB.";
    return;
  }
  busy.value = true;
  try {
    await apiUpload(`/servers/${props.serverId}/card-background`, file);
    await refresh();
    done.value = true;
  } catch (e) {
    fail(e);
  } finally {
    busy.value = false;
  }
}

async function removeImage(): Promise<void> {
  error.value = "";
  done.value = false;
  busy.value = true;
  try {
    await api(`/servers/${props.serverId}/card-background`, { method: "DELETE" });
    await refresh();
  } catch (e) {
    fail(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="rounded-xl border border-ink-700 bg-ink-900 p-6">
    <h3 class="text-lg font-semibold">Card background</h3>
    <p class="mt-2 text-sm text-ink-400">The picture behind this server's card in the server list.</p>

    <div class="relative mt-5 h-28 overflow-hidden rounded-xl border border-ink-700 bg-ink-800">
      <img
        v-if="preview"
        :src="preview"
        alt=""
        loading="lazy"
        decoding="async"
        class="h-full w-full object-cover opacity-75"
      />
      <span class="card-bg-shade absolute inset-0"></span>
      <span class="absolute bottom-3 left-4 text-sm font-semibold text-ink-100">Preview</span>
    </div>

    <p v-if="error" role="alert" class="mt-4 rounded-md border border-bad/40 bg-bad/10 px-3 py-2 text-sm text-bad">
      {{ error }}
    </p>

    <fieldset class="mt-5 space-y-2" :disabled="busy">
      <legend class="sr-only">Card background</legend>
      <label
        v-for="option in MODES"
        :key="option.value"
        class="flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 transition"
        :class="mode === option.value ? 'border-accent-500/60 bg-ink-950' : 'border-ink-700 hover:border-ink-600'"
      >
        <input v-model="mode" type="radio" name="card-bg-mode" :value="option.value" class="mt-1 accent-accent-500" />
        <span>
          <span class="block text-sm text-ink-100">{{ option.label }}</span>
          <span class="block text-xs text-ink-400">
            {{ option.hint }}
            <template v-if="option.value === 'auto' && eggName">Egg: {{ eggName }}.</template>
          </span>
        </span>
      </label>
    </fieldset>

    <div v-if="mode === 'preset'" class="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3">
      <button
        v-for="preset in presets"
        :key="preset.key"
        type="button"
        class="group relative h-16 overflow-hidden rounded-lg border text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-500/50"
        :class="presetKey === preset.key ? 'border-accent-500 ring-1 ring-accent-500' : 'border-ink-700 hover:border-ink-600'"
        :aria-pressed="presetKey === preset.key"
        @click="presetKey = preset.key"
      >
        <img :src="preset.url" alt="" loading="lazy" decoding="async" class="h-full w-full object-cover" />
        <span class="absolute inset-x-0 bottom-0 bg-ink-950/75 px-2 py-1 text-xs text-ink-100">{{ preset.label }}</span>
      </button>
    </div>

    <div v-if="mode === 'upload'" class="mt-4 flex flex-wrap items-center gap-3">
      <input ref="fileInput" type="file" accept="image/png,image/jpeg,image/webp" class="hidden" @change="upload" />
      <button
        type="button"
        :disabled="busy"
        class="rounded-lg border border-ink-700 px-4 py-2 text-sm transition hover:border-ink-600 disabled:opacity-60"
        @click="fileInput?.click()"
      >
        {{ state.card_background_has_image ? "Choose another image" : "Choose image" }}
      </button>
      <button
        v-if="state.card_background_has_image"
        type="button"
        :disabled="busy"
        class="rounded-lg border border-bad/50 px-4 py-2 text-sm text-bad transition hover:bg-bad/10 disabled:opacity-60"
        @click="removeImage"
      >
        Remove image
      </button>
      <span class="text-xs text-ink-400">A wide picture works best, about 2:1.</span>
    </div>

    <div class="mt-5 flex items-center gap-3">
      <button
        type="button"
        :disabled="busy || !changed"
        class="rounded-lg bg-accent-500 px-4 py-2 text-sm font-semibold text-ink-950 transition hover:bg-accent-400 disabled:cursor-not-allowed disabled:opacity-40"
        @click="save"
      >
        {{ busy ? "Saving…" : "Save" }}
      </button>
      <span v-if="done" class="text-sm text-ink-300">Saved.</span>
    </div>
  </div>
</template>
