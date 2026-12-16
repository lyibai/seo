import { createApp } from 'vue'
import 'morya-ui/styles.css'
import './styles.css'
import App from './App.vue'
import router from './router'
import { initTheme } from './theme'

initTheme()
createApp(App).use(router).mount('#app')
