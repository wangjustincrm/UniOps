import { useQuery } from '@tanstack/react-query'
import { epmsApi } from '@/lib/api'

export interface PublicBranding {
  name: string
  tagline: string | null
  logo_data_url: string | null
  module?: string | null
}

/** HR branding — shared company name/logo from epms-api, HR-specific tagline. */
export function useBranding() {
  return useQuery<PublicBranding>({
    queryKey: ['public-branding', 'hr'],
    queryFn: () => epmsApi.get<PublicBranding>('/api/v1/config/public/branding?module=hr'),
    staleTime: 5 * 60_000,
    retry: 1,
  })
}
