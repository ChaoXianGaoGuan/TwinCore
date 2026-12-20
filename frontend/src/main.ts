import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { createRouter, createWebHashHistory } from 'vue-router'
import App from './App.vue'
import Instances from './modules/model/pages/Instances.vue'
import Types from './modules/model/pages/Types.vue'
import Monitor from './modules/monitor/pages/Monitor.vue'
import './styles/style.css'
import './modules/model/management.css'
import './modules/monitor/monitor.css'
import './modules/alarms/alerts.css'
import Alerts from './modules/alarms/pages/Alerts.vue'

// 兼容首版分享链接 /studio/#m1，并保留 FastAPI 原有的静态文件挂载。
if (location.hash.length > 1 && !location.hash.startsWith('#/')) {
  history.replaceState(null, '', '#/instances?id=' + location.hash.slice(1))
}
const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/alerts', name: 'alerts', component: Alerts },
    { path: '/rules', name: 'rules', component: Alerts },
    { path: '/live', name: 'live', component: Monitor },
    { path: '/history', name: 'history', component: Monitor },
    { path: '/instances', name: 'instances', component: Instances },
    { path: '/types', name: 'types', component: Types, props: { relation: false } },
    { path: '/relations', name: 'relations', component: Types, props: { relation: true } },
    { path: '/graph', name: 'graph', component: Instances },
    { path: '/:pathMatch(.*)*', redirect: '/instances' },
  ],
})
createApp(App).use(createPinia()).use(router).mount('#app')
