<script setup lang="ts">
// Linux or Windows for the node install command.
import { useI18n } from "vue-i18n";

import type { NodePlatform } from "../lib/nodeInstall";

const model = defineModel<NodePlatform>({ required: true });
const { t } = useI18n();
const options: NodePlatform[] = ["linux", "windows"];
</script>

<template>
  <div class="inline-flex rounded-md border border-ink-700 p-0.5 text-xs" role="radiogroup" :aria-label="t('nodes.platform')">
    <button
      v-for="option in options"
      :key="option"
      type="button"
      role="radio"
      :aria-checked="model === option"
      class="rounded px-3 py-1 transition"
      :class="model === option ? 'bg-accent-500/15 text-accent-300' : 'text-ink-300 hover:text-ink-100'"
      @click="model = option"
    >
      {{ t(`nodes.platforms.${option}`) }}
    </button>
  </div>
  <p class="mt-2 text-xs text-ink-400">{{ t(`nodes.platformHints.${model}`) }}</p>
</template>
