import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { agreementAttachmentService } from '@/services/agreementAttachments'

export function useAgreementAttachments(agreementId: string) {
  return useQuery({
    queryKey: ['agreement-attachments', agreementId],
    queryFn: () => agreementAttachmentService.list(agreementId),
    enabled: Boolean(agreementId),
  })
}

// A deposit agreement's upload / removal is written to its Audit History
// (epms-api, ISS-0276), so the events are re-read with the list.
const refreshEvents = (queryClient: ReturnType<typeof useQueryClient>, agreementId: string) =>
  void queryClient.invalidateQueries({ queryKey: ['agreements', agreementId, 'events'] })

// No onError alert: AgreementDetailPage shows a refusal under its Attachments
// heading (mutation.error).
export function useUploadAgreementAttachment(agreementId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (file: File) => agreementAttachmentService.upload(agreementId, file),
    onSuccess: () => {
      refreshEvents(queryClient, agreementId)
      return queryClient.invalidateQueries({ queryKey: ['agreement-attachments', agreementId] })
    },
  })
}

export function useDeleteAgreementAttachment(agreementId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (attId: string) => agreementAttachmentService.delete(agreementId, attId),
    onSuccess: () => {
      refreshEvents(queryClient, agreementId)
      return queryClient.invalidateQueries({ queryKey: ['agreement-attachments', agreementId] })
    },
  })
}
