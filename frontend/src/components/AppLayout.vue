<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";

import { loadPanel, panelState } from "../lib/panel";
import { auth } from "../stores/auth";
import LogoMark from "./LogoMark.vue";
import NavIcon from "./NavIcon.vue";
import CopyrightFooter from "./CopyrightFooter.vue";

const props = withDefaults(
  defineProps<{ title: string; subtitle?: string; area?: "user" | "admin"; wide?: boolean; minimal?: boolean; hero?: boolean; hideHeader?: boolean; pinFooter?: boolean }>(),
  { area: "user", minimal: false },
);

interface NavItem {
  label: string;
  to: string | null;
  badge?: string;
  icon?: string;
}

interface NavSection {
  heading: string;
  items: NavItem[];
}

const { t } = useI18n();
const router = useRouter();
const route = useRoute();

// Mobile: the sidebar becomes a drawer that the hamburger button opens.
const menuOpen = ref(false);

function closeMenu() {
  menuOpen.value = false;
}

// Any link or button inside the drawer (page links and the server tabs) closes it.
function onDrawerClick(event: MouseEvent) {
  if ((event.target as HTMLElement | null)?.closest("a, button")) closeMenu();
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === "Escape") closeMenu();
}

watch(() => route.fullPath, closeMenu);
watch(menuOpen, (open) => {
  document.body.style.overflow = open ? "hidden" : "";
});

onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
  document.body.style.overflow = "";
});

onMounted(() => void loadPanel());

const sections = computed<NavSection[]>(() => {
  if (props.area === "admin") {
    return [
      {
        heading: t("nav.administration"),
        items: [
          { label: t("nav.overview"), to: "/admin", icon: "overview" },
        ],
      },
      {
        heading: t("nav.infrastructure"),
        items: [
          { label: t("nav.nodes"), to: "/admin/nodes", icon: "nodes" },
          { label: t("nav.locations"), to: "/admin/locations", icon: "locations" },
          { label: t("nav.databaseHosts"), to: "/admin/databases", icon: "database" },
          { label: t("nav.storage"), to: "/admin/storage", icon: "cloud" },
        ],
      },
      {
        heading: t("nav.groupServers"),
        items: [
          { label: t("nav.allServers"), to: "/admin/servers", icon: "servers" },
          { label: t("nav.eggs"), to: "/admin/eggs", icon: "egg" },
          { label: t("nav.marketplace"), to: "/admin/marketplace", icon: "store" },
        ],
      },
      {
        heading: t("nav.system"),
        items: [
          { label: t("nav.users"), to: "/admin/users", icon: "users" },
          { label: t("nav.notifications"), to: "/admin/notifications", icon: "bell" },
          { label: t("nav.activity"), to: "/admin/activity", icon: "shield" },
          { label: t("nav.guide"), to: "/admin/guide", icon: "book" },
        ],
      },
    ];
  }
  return [
    {
      heading: t("nav.account"),
      items: [
        { label: t("nav.servers"), to: "/", icon: "servers" },
        { label: t("nav.apiKeys"), to: "/api-keys", icon: "key" },
        { label: t("nav.sshKeys"), to: "/ssh-keys", icon: "terminal" },
        ...(auth.state.user?.is_admin
          ? [{ label: t("nav.adminPanel"), to: "/admin", badge: t("nav.adminBadge"), icon: "shield" }]
          : []),
      ],
    },
  ];
});

const switchLink = computed<{ label: string; to: string; badge?: string } | null>(() => {
  if (props.area === "admin") {
    return { label: t("nav.backToPanel"), to: "/" };
  }
  return null;
});

const paletteKey = /Mac|iPhone|iPad/.test(navigator.userAgent) ? "⌘K" : "Ctrl K";

function openPalette() {
  window.dispatchEvent(new Event("epicwing:palette"));
}

async function logout() {
  try {
    await auth.logout();
  } finally {
    await router.push({ name: "login" });
  }
}
</script>

<template>
  <div class="flex" :class="props.minimal ? 'server-detail-shell h-dvh overflow-hidden' : props.pinFooter ? 'h-dvh overflow-hidden' : 'min-h-dvh'">
    <div
      v-if="menuOpen"
      class="fixed inset-0 z-40 bg-black/60 md:hidden"
      aria-hidden="true"
      @click="closeMenu"
    ></div>

    <aside
      id="main-menu"
      class="fixed inset-y-0 left-0 z-50 flex h-dvh w-72 max-w-[85vw] shrink-0 flex-col border-r border-ink-700 bg-ink-900 transition-transform duration-200 md:sticky md:top-0 md:z-auto md:w-60 md:max-w-none md:translate-x-0"
      :class="menuOpen ? 'translate-x-0' : '-translate-x-full'"
      @click="onDrawerClick"
    >
      <div class="flex items-center gap-2.5 py-5" :class="props.minimal ? 'justify-center px-3' : 'px-5'">
        <RouterLink to="/" class="flex items-center gap-2.5 rounded outline-offset-4">
          <LogoMark class="h-6 w-6 text-accent-500" />
          <span class="text-base font-semibold tracking-tight">{{ panelState.name }}</span>
        </RouterLink>
        <span
          v-if="area === 'admin'"
          class="ml-auto rounded bg-accent-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-accent-400"
        >
          {{ t("nav.adminBadge") }}
        </span>
      </div>

      <nav v-if="!props.minimal" class="flex-1 overflow-y-auto px-3 pb-4">
        <div v-for="section in sections" :key="section.heading" class="mb-6">
          <p class="px-3 pb-2 text-[11px] font-medium uppercase tracking-wider text-ink-400">
            {{ section.heading }}
          </p>
          <template v-for="item in section.items" :key="item.label">
            <RouterLink
              v-if="item.to"
              :to="item.to"
              class="mb-0.5 block rounded-md px-3 py-2.5 text-sm text-ink-300 transition hover:bg-ink-800 hover:text-ink-100 md:py-1.5"
              exact-active-class="!bg-accent-500/15 !text-accent-400"
            >
              <span class="flex items-center justify-between gap-2">
                <span class="flex items-center gap-2.5"><NavIcon v-if="item.icon" :name="item.icon" />{{ item.label }}</span>
                <span
                  v-if="item.badge"
                  class="rounded bg-accent-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-accent-400"
                >{{ item.badge }}</span>
              </span>
            </RouterLink>
            <div
              v-else
              class="mb-0.5 flex cursor-not-allowed items-center justify-between rounded-md px-3 py-1.5 text-sm text-ink-600"
            >
              <span class="flex items-center gap-2.5"><NavIcon v-if="item.icon" :name="item.icon" />{{ item.label }}</span>
              <span class="text-[10px] uppercase tracking-wide">{{ t("common.soon") }}</span>
            </div>
          </template>
        </div>
      </nav>

      <div v-else class="flex min-h-0 flex-1 flex-col px-3 pb-4">
        <nav class="flex-1 overflow-y-auto border-t border-ink-700 pt-8">
          <slot name="sidebar" />
        </nav>
        <slot name="sidebar-footer" />
      </div>

      <div v-if="props.minimal" class="border-t border-ink-700 p-4 md:hidden">
        <button class="text-sm text-ink-300 transition hover:text-accent-400" @click="logout">
          {{ t("common.signOut") }}
        </button>
      </div>

      <div v-if="!props.minimal" class="space-y-3 border-t border-ink-700 p-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <button
          type="button"
          class="flex w-full items-center gap-2 rounded-md border border-ink-700 px-3 py-1.5 text-sm text-ink-400 transition hover:border-ink-600 hover:text-ink-100"
          @click="openPalette"
        >
          <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m21 21-4.3-4.3M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z" /></svg>
          <span class="flex-1 text-left">Search</span>
          <kbd class="font-mono text-[11px] text-ink-500">{{ paletteKey }}</kbd>
        </button>
        <RouterLink
          v-if="switchLink"
          :to="switchLink.to"
          class="flex items-center justify-between text-sm text-ink-300 transition hover:text-accent-400"
        >
          <span>{{ switchLink.label }}</span>
          <span
            v-if="switchLink.badge"
            class="rounded bg-accent-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-accent-400"
          >
            {{ switchLink.badge }}
          </span>
        </RouterLink>
        <RouterLink
          v-if="area === 'user'"
          to="/settings"
          class="block text-sm text-ink-300 transition hover:text-accent-400"
          exact-active-class="!text-accent-400"
        >
          {{ t("nav.settings") }}
        </RouterLink>
        <button class="text-sm text-ink-300 transition hover:text-accent-400" @click="logout">
          {{ t("common.signOut") }}
        </button>
      </div>
    </aside>

    <div class="flex min-w-0 flex-1 flex-col">
      <header class="sticky top-0 z-30 border-b border-ink-700 bg-ink-900 pt-[env(safe-area-inset-top)] md:hidden">
        <div class="flex items-center gap-3 px-3 py-2">
          <button
            type="button"
            class="flex h-10 w-10 shrink-0 items-center justify-center rounded-md text-ink-200 hover:bg-ink-800"
            aria-label="Menu"
            aria-controls="main-menu"
            :aria-expanded="menuOpen"
            @click="menuOpen = !menuOpen"
          >
            <svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
          </button>
          <RouterLink to="/" class="flex min-w-0 flex-1 items-center gap-2">
            <LogoMark class="h-5 w-5 shrink-0 text-accent-500" />
            <span class="truncate text-sm font-semibold">{{ props.minimal ? title : panelState.name }}</span>
          </RouterLink>
          <button type="button" class="flex h-10 w-10 shrink-0 items-center justify-center rounded-md text-ink-300 hover:bg-ink-800" aria-label="Search" @click="openPalette"><svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m21 21-4.3-4.3M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z" /></svg></button>
        </div>
      </header>

      <main class="min-w-0 flex-1" :class="props.minimal || props.pinFooter ? 'overflow-y-auto' : ''">
        <div class="page-in w-full px-3 py-4 sm:px-4 sm:py-6 lg:px-8" :class="wide ? 'mx-auto max-w-[2400px]' : 'mx-auto max-w-[2000px]'">
          <div v-if="!hideHeader" class="mb-5 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between sm:gap-4">
            <div class="min-w-0">
              <h1 class="break-words text-2xl font-semibold tracking-tight sm:text-3xl">{{ title }}</h1>
              <p v-if="subtitle" class="mt-1 text-sm text-ink-400">{{ subtitle }}</p>
            </div>
            <slot name="actions" />
          </div>
          <slot />
        </div>
      </main>
      <CopyrightFooter />
    </div>
  </div>
</template>
