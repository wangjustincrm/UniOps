import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import '../src/ui/styles.css'
import './gallery.css'
import { Gallery } from './Gallery'

const phone = document.documentElement.dataset.view === 'phone'
createRoot(document.getElementById('root')!).render(
  <StrictMode><Gallery view={phone ? 'phone' : 'full'} phoneSrc="phone.html" /></StrictMode>,
)
