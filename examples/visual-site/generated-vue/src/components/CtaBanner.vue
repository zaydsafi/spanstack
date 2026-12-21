<!-- spanstack:generated sha256=f5178d669f921024449c474d807c2073a09f6c6a1ce53700eb1e9cac5405d7d5 — edit with care; regeneration refuses to overwrite manual edits without force -->
<script setup lang="ts">
const props = defineProps<{
  title?: string;
  action?: string;
}>();
</script>

<template>
    <section class="ss-section ss-node-n-051">
      <div class="ss-container ss-node-n-052">
        <h2 class="ss-heading">{{ props.title }}</h2>
        <slot></slot>
        <a class="ss-button ss-button-primary" href="/login">{{ props.action }}</a>
      </div>
    </section>
</template>
