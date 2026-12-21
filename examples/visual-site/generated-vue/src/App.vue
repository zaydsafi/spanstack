<!-- spanstack:generated sha256=c25933e118ef72ae3f5bd2b8f20e4f84e0b47df106835358a4faba2a01cb3f7b — edit with care; regeneration refuses to overwrite manual edits without force -->
<script setup lang="ts">
import Home from "./pages/Home.vue";
import Login from "./pages/Login.vue";
import Dashboard from "./pages/Dashboard.vue";
const pages: Record<string, any> = { "/": Home, "/login": Login, "/dashboard": Dashboard };
const Current = pages[window.location.pathname] ?? Home;
</script>

<template>
  <component :is="Current" />
</template>
<style src="./styles.css"></style>
