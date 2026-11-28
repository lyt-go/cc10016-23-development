import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import PatrolShiftView from '@/views/PatrolShiftView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/patrol-shift', name: 'patrol-shift', component: PatrolShiftView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
