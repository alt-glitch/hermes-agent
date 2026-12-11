/** Files the bundler turns into URLs or side-effect stylesheets. */

declare module '*.css'
declare module '*.svg' {
  const url: string
  export default url
}
declare module '*.jsonl' {
  const text: string
  export default text
}
