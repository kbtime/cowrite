/** Strip review-only HTML wrappers and internal comments to produce clean Markdown. */
export function stripReviewMarks(markdown: string): string {
  return markdown
    .replace(/<\/?(?:span|mark|u)\b[^>]*>/gi, '')
    .replace(/<!--\s*cowrite[\s\S]*?-->/g, '')
}
