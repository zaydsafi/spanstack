<!-- spanstack:generated sha256=6bc606d46dacacf394135897d964ff857e8dcab92764192367aefb3e130051d6 — edit with care; regeneration refuses to overwrite manual edits without force -->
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
