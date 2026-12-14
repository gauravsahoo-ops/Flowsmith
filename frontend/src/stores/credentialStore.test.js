import { beforeEach, describe, expect, it, vi } from 'vitest'

const listCredentials = vi.fn()
const listCredentialTypes = vi.fn()
const createCredential = vi.fn()

vi.mock('../api', () => ({
  api: {
    listCredentials: (...args) => listCredentials(...args),
    listCredentialTypes: (...args) => listCredentialTypes(...args),
    createCredential: (...args) => createCredential(...args),
  },
}))

import { useCredentialStore } from './credentialStore'

describe('credentialStore load/create race', () => {
  beforeEach(() => {
    listCredentials.mockReset()
    listCredentialTypes.mockReset().mockResolvedValue([])
    createCredential.mockReset()
    useCredentialStore.setState({ credentials: [], types: [], loaded: false, version: 0 })
  })

  it('does not let an in-flight load overwrite a newer create', async () => {
    let resolveLoad
    listCredentials.mockReturnValue(new Promise((resolve) => { resolveLoad = resolve }))
    createCredential.mockResolvedValue({ id: 'cred_new', name: 'New', type: 'smtp' })

    const loading = useCredentialStore.getState().load()
    await useCredentialStore.getState().create({ name: 'New', type: 'smtp', data: {} })
    resolveLoad([])
    await loading

    expect(useCredentialStore.getState().credentials.map((c) => c.id)).toEqual(['cred_new'])
  })
})
