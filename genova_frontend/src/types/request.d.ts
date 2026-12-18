declare module '@/utils/request.js' {
  import { AxiosInstance } from 'axios'
  export function refreshAccessToken(): Promise<string>
  const request: AxiosInstance
  export default request
}

declare module '@/utils/request' {
  import { AxiosInstance } from 'axios'
  export function refreshAccessToken(): Promise<string>
  const request: AxiosInstance
  export default request
}
