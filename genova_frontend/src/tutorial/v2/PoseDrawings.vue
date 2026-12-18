<script setup lang="ts">
import MoleculeViewer from '@/components/common/MoleculeViewer.vue'
defineProps<{ structures: { label: string; sdf: string }[] }>()
</script>

<template>
  <div class="flex flex-wrap gap-2" data-tour-drawings>
    <figure v-for="item in structures" :key="item.label" class="min-w-36 flex-1 text-center">
      <figcaption>{{ item.label }}</figcaption>
      <MoleculeViewer :smiles="item.sdf" regenerate-coords remove-hs width="100%" height="160px" />
    </figure>
  </div>
</template>
