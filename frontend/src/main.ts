import '@fontsource-variable/plus-jakarta-sans'
import '@fontsource-variable/inter'
import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import './styles/atelier-jewel.css'
import './styles/element-overrides.css'

import App from './App.vue'
import { registerDirectives } from './directives'
import router from './router'
import pinia from './stores'

const app = createApp(App)

app.use(pinia)
app.use(router)
app.use(ElementPlus, { locale: zhCn })
registerDirectives(app)

app.mount('#app')
