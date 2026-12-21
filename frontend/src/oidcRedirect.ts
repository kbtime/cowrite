export const oidcRedirect = {
  replace(url: string): void {
    if (typeof window !== 'undefined') {
      window.location.replace(url)
    }
  },
}
