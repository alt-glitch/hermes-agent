/** PNG files the bundler turns into URLs (the setup screens' drawings). */

declare module '*.png' {
  const url: string
  export default url
}
