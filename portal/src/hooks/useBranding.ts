import { useQuery } from '@tanstack/react-query'
import { epmsApi } from '@/lib/api'

export interface PublicBranding {
  name: string
  tagline: string | null
  logo_data_url: string | null
  module?: string | null
}

/**
 * Company branding (name / tagline / logo) for a specific module.
 * `module` selects which tagline the backend resolves (default 'portal').
 * Name and logo are shared across all modules.
 */
export function useBranding(module = 'portal') {
  return useQuery<PublicBranding>({
    queryKey: ['public-branding', module],
    queryFn: () => epmsApi.get<PublicBranding>(`/config/public/branding?module=${module}`),
    staleTime: 5 * 60_000,
    retry: 1,
  })
}

/** The Portal sidebar brand: company name, Portal tagline and logo from
 *  Company Settings. Used by PortalSidebar and by the Admin Panel's own
 *  sidebar, which drew a fixed "U" / "UniOps · Admin Panel" instead
 *  (ISS-0306 point 9). */
export function usePortalBrand() {
  const { data: branding } = useBranding('portal')
  return {
    name: branding?.name || 'UniOps',
    tagline: branding?.tagline || 'Admin Portal',
    logoUrl: branding?.logo_data_url || null,
  }
}
