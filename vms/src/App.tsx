import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import AppLayout from '@/components/layout/AppLayout'
import RegistrationPage from '@/pages/public/RegistrationPage'

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1 } },
})

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          {/* Public visitor registration form: no login, outside the VMS layout
              (which sends anyone without a session to the Portal). */}
          <Route path="/register/:token" element={<RegistrationPage />} />
          {/* AppLayout owns all in-app rendering via the tab host. */}
          <Route path="/*" element={<AppLayout />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
