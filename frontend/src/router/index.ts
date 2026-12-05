import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import FireControlDashboard from '@/views/FireControlDashboard.vue'
import SettlementView from '@/views/SettlementView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/dashboard', name: 'dashboard', component: FireControlDashboard },
    // 灾后恢复按方案进入分段结算审核，须排在通用模块路由之前。
    { path: '/rehab_plan/:planId/settlements', name: 'settlement', component: SettlementView, props: true },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
