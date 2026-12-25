/**
 * 企业微信 JSSDK 扫码封装与样衣二维码/条形码统一解析工具（PAGE-007 & /h5/sample-scan）
 */

export interface WecomScanResult {
  resultStr?: string
  errMsg?: string
}

export interface WecomScanOptions {
  needResult?: 0 | 1
  scanType?: Array<'qrCode' | 'barCode'>
  success?: (res: WecomScanResult) => void
  fail?: (err: unknown) => void
  cancel?: () => void
}

export interface WecomWxBridge {
  scanQRCode?: (options: WecomScanOptions) => void
}

declare global {
  interface Window {
    wx?: WecomWxBridge
  }
}

/**
 * 统一解析扫码枪或企微扫码返回的原始载荷，提取标准样衣唯一码 (sample_code)：
 * 支持：
 * 1. 后端标准 URI：`apparel-cockpit://sample/SMP-202612-ABCD1234?zone=A区`
 * 2. JSON 字符串：`{"sample_code":"SMP-202612-ABCD1234"}`
 * 3. URL 查询参数：`https://.../h5/sample-scan?sample_code=SMP-202612-ABCD1234`
 * 4. 企微带前缀条码：`CODE_128,SMP-202612-ABCD1234`
 * 5. 纯样衣编码：`SMP-202612-ABCD1234`
 */
export function parseScannedSampleCode(rawInput: string): string {
  const trimmed = rawInput.trim()
  if (!trimmed) {
    return ''
  }

  // 1. JSON 载荷
  if (trimmed.startsWith('{') && trimmed.endsWith('}')) {
    try {
      const parsed = JSON.parse(trimmed) as Record<string, unknown>
      const fromJson = parsed.sample_code ?? parsed.sampleCode ?? parsed.code
      if (typeof fromJson === 'string' && fromJson.trim()) {
        return fromJson.trim().toUpperCase()
      }
    } catch {
      // Fall through to URI/plain parsing
    }
  }

  // 2. 后端标准 URI `apparel-cockpit://sample/{sample_code}?zone=...`
  const customUriMatch = /^apparel-cockpit:\/\/sample\/([^?\s#]+)/i.exec(trimmed)
  if (customUriMatch?.[1]) {
    return decodeURIComponent(customUriMatch[1]).trim().toUpperCase()
  }

  // 3. HTTP(S) 链接带 sample_code / code 查询参数
  if (/^https?:\/\//i.test(trimmed)) {
    try {
      const url = new URL(trimmed)
      const qCode = url.searchParams.get('sample_code') ?? url.searchParams.get('code')
      if (qCode && qCode.trim()) {
        return qCode.trim().toUpperCase()
      }
      const lastSeg = url.pathname.split('/').filter(Boolean).pop()
      if (lastSeg) {
        return decodeURIComponent(lastSeg).trim().toUpperCase()
      }
    } catch {
      // Fall through
    }
  }

  // 4. 企微条形码格式 `CODE_128,SMP-202612-ABCD1234`
  if (trimmed.includes(',')) {
    const parts = trimmed.split(',').map((s) => s.trim()).filter(Boolean)
    const candidate = parts[parts.length - 1]
    if (candidate) {
      return candidate.toUpperCase()
    }
  }

  return trimmed.toUpperCase()
}

export function isWecomScanAvailable(): boolean {
  return (
    typeof window !== 'undefined' &&
    Boolean(window.wx && typeof window.wx.scanQRCode === 'function')
  )
}

/**
 * 调用企业微信 `wx.scanQRCode` 扫描吊牌二维码/条码并返回解析后的 `sample_code`
 */
export function scanWecomQrCode(): Promise<{ raw: string; sampleCode: string }> {
  return new Promise((resolve, reject) => {
    if (!isWecomScanAvailable() || !window.wx?.scanQRCode) {
      reject(new Error('当前环境未注入企业微信 JSSDK (wx.scanQRCode)，请使用下方手动/扫码枪输入框'))
      return
    }

    window.wx.scanQRCode({
      needResult: 1,
      scanType: ['qrCode', 'barCode'],
      success: (res: WecomScanResult) => {
        const raw = (res?.resultStr ?? '').trim()
        const sampleCode = parseScannedSampleCode(raw)
        if (!sampleCode) {
          reject(new Error('未从二维码中识别到有效样衣编码'))
          return
        }
        resolve({ raw, sampleCode })
      },
      fail: (err: unknown) => {
        const message =
          err instanceof Error
            ? err.message
            : typeof err === 'object' && err !== null && 'errMsg' in err
              ? String((err as Record<string, unknown>).errMsg)
              : '企微扫码调用失败'
        reject(new Error(message))
      },
      cancel: () => {
        reject(new Error('已取消扫码'))
      },
    })
  })
}
