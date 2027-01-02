<script setup>
import EmptyState from '../components/EmptyState.vue'
</script>

<template>
  <div class="card">
    <h1 class="visually-hidden">Page not found</h1>
    <EmptyState icon="🧭" title="Page not found" hint="There is no page at this address.">
      <router-link to="/" class="btn">Go to dashboard</router-link>
    </EmptyState>
  </div>
</template>
