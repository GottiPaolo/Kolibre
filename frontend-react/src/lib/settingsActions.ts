// Azioni reali per la tab "Profilo" di Impostazioni (Fase 8) — porting 1:1
// degli endpoint usati da frontend/src/App.vue (loadProfile/saveProfile/
// uploadProfilePhoto/removeProfilePhoto). Dalla tappa 3 del piano API (parte
// 3a) passa da v1 (backend/app/api/users_v1.py): GET+PATCH /api/v1/users/me,
// PUT+DELETE /api/v1/users/me/photo. Le chiavi sono quelle inglesi di v1
// (`full_name`; `photo_url` porta l'indirizzo v1 della foto).
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { components } from '@/api/schema'

/** Chi sta guardando, coi permessi del suo account (`is_admin`, `can_*`). */
export type Me = components['schemas']['User']

export function useMe() {
  return useQuery({
    queryKey: ['users', 'me'],
    queryFn: async (): Promise<Me> => {
      const { data, error } = await api.GET('/api/v1/users/me')
      if (error) throw error
      return data
    },
  })
}

/** Un campo omesso non si tocca; `full_name` vuoto lo toglie. */
export type ProfileUpdatePayload = components['schemas']['ProfileUpdate']

export async function updateProfile(payload: ProfileUpdatePayload): Promise<Me> {
  const { data, error } = await api.PATCH('/api/v1/users/me', { body: payload })
  if (error) throw error
  return data
}

export async function uploadProfilePhoto(file: File): Promise<Me> {
  const { data, error } = await api.PUT('/api/v1/users/me/photo', {
    // @ts-expect-error openapi-fetch vuole il body JSON-shaped anche per multipart; il bodySerializer sotto lo trasforma davvero (stesso pattern di lib/authorActions.ts).
    body: { file },
    bodySerializer() {
      const form = new FormData()
      form.append('file', file)
      return form
    },
  })
  if (error) throw error
  return data
}

export async function removeProfilePhoto(): Promise<Me> {
  const { data, error } = await api.DELETE('/api/v1/users/me/photo')
  if (error) throw error
  return data
}
