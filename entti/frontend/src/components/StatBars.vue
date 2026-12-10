<script setup>
defineProps({ rows: { type: Array, default: () => [] }, clickable: Boolean })
defineEmits(['select'])
</script>
<template>
  <div class="stat-bars">
    <p v-if="!rows.length" class="empty">暂无病例</p>
    <component :is="clickable && r.key ? 'button' : 'div'" v-for="r in rows" :key="r.key"
               class="stat-bar" :class="{ unknown: !r.key }" @click="clickable && r.key && $emit('select', r.key)">
      <span class="bar-label" :title="r.label">{{ r.label }}</span>
      <span class="track"><i :style="{ width: `${r.pct || 0}%` }"></i></span>
      <b>{{ r.count }}</b><small>{{ r.pct ?? '—' }}%</small>
    </component>
  </div>
</template>
<style scoped>
.stat-bars { display: grid; gap: 9px; }
.stat-bar { display: grid; grid-template-columns: minmax(70px, 1fr) minmax(40px, 1.1fr) 32px 48px; align-items: center; gap: 9px; font: inherit; font-size: 13px; width: 100%; text-align: left; background: none; border: 0; padding: 2px 0; color: var(--ink); }
button.stat-bar { cursor: pointer; }
button.stat-bar:hover .bar-label { color: var(--primary); text-decoration: underline; }
.bar-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.track { height: 7px; background: var(--fog); border-radius: 10px; overflow: hidden; }
.track i { display: block; height: 100%; background: var(--primary); border-radius: inherit; }
.unknown .track i { background: #a9b1bc; }
.stat-bar b, .stat-bar small { text-align: right; font-variant-numeric: tabular-nums; }
.stat-bar small, .empty { color: var(--graphite); font-size: 12px; }
</style>
