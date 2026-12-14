import { huks } from '@kit.UniversalKeystoreKit';
import { cryptoFramework } from '@kit.CryptoArchitectureKit';
import { preferences } from '@kit.ArkData';
import { util } from '@kit.ArkTS';
import { BusinessError } from '@kit.BasicServicesKit';

/**
 * HUKS 硬件钥匙串凭据存储（DESIGN_CLIENTS_PARITY.md §4.2）。
 *
 * - 在鸿蒙 TEE（HUKS）内生成并持有不可导出的 AES-256-GCM 主密钥；
 * - API Bearer Token 使用随机 12 字节 IV 加密为 `huks_v1:<ivHex>:<cipherTagHex>` 落盘，
 *   绝不在 Preferences 中落明文 Token；
 * - 兼容首次从旧版明文键 `api_token` 平滑迁移并擦除明文。
 */

const KEY_ALIAS: string = 'avera_token_aes256_gcm_v1';
const PREF_ENC_TOKEN: string = 'avera_token_huks_v1';
const AAD_TEXT: string = 'io.github.dogmicats.avera.vault.v1';
const GCM_TAG_BYTES: number = 16;

function bytesToHex(buf: Uint8Array): string {
  const hex: string[] = [];
  for (let i = 0; i < buf.length; i++) {
    const h: string = buf[i].toString(16);
    hex.push(h.length < 2 ? `0${h}` : h);
  }
  return hex.join('');
}

function hexToBytes(hex: string): Uint8Array {
  const clean: string = hex.trim();
  const n: number = Math.floor(clean.length / 2);
  const out = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    out[i] = parseInt(clean.substring(i * 2, i * 2 + 2), 16);
  }
  return out;
}

function utf8Encode(text: string): Uint8Array {
  const enc = new util.TextEncoder();
  return enc.encodeInto(text);
}

function utf8Decode(buf: Uint8Array): string {
  const dec = util.TextDecoder.create('utf-8');
  return dec.decodeToString(buf);
}

function randomNonce12(): Uint8Array {
  try {
    const rand = cryptoFramework.createRandom();
    const blob = rand.generateRandomSync(12);
    if (blob.data.length === 12) {
      return blob.data;
    }
  } catch (err) {
    // fallback below
  }
  const out = new Uint8Array(12);
  for (let i = 0; i < 12; i++) {
    out[i] = Math.floor(Math.random() * 256);
  }
  return out;
}

export class SecureVault {
  private static keyReady: boolean = false;

  private static async ensureKey(): Promise<boolean> {
    if (SecureVault.keyReady) {
      return true;
    }
    try {
      const checkOpts: huks.HuksOptions = { properties: [] };
      const exists: boolean = await huks.isKeyItemExist(KEY_ALIAS, checkOpts);
      if (exists) {
        SecureVault.keyReady = true;
        return true;
      }
    } catch (err) {
      // 12000013 = key not exist; fall through to generate
    }

    const genProps: Array<huks.HuksParam> = [
      { tag: huks.HuksTag.HUKS_TAG_ALGORITHM, value: huks.HuksKeyAlg.HUKS_ALG_AES },
      { tag: huks.HuksTag.HUKS_TAG_KEY_SIZE, value: huks.HuksKeySize.HUKS_AES_KEY_SIZE_256 },
      {
        tag: huks.HuksTag.HUKS_TAG_PURPOSE,
        value: huks.HuksKeyPurpose.HUKS_KEY_PURPOSE_ENCRYPT | huks.HuksKeyPurpose.HUKS_KEY_PURPOSE_DECRYPT
      },
      { tag: huks.HuksTag.HUKS_TAG_BLOCK_MODE, value: huks.HuksCipherMode.HUKS_MODE_GCM },
      { tag: huks.HuksTag.HUKS_TAG_PADDING, value: huks.HuksKeyPadding.HUKS_PADDING_NONE }
    ];
    try {
      await huks.generateKeyItem(KEY_ALIAS, { properties: genProps });
      SecureVault.keyReady = true;
      return true;
    } catch (error) {
      const e = error as BusinessError;
      console.error(`[avera] HUKS generateKey failed: ${e.code} ${e.message}`);
      return false;
    }
  }

  static async encrypt(plain: string): Promise<string> {
    if (plain.length === 0) {
      return '';
    }
    const ok: boolean = await SecureVault.ensureKey();
    if (!ok) {
      return '';
    }
    const nonce: Uint8Array = randomNonce12();
    const aad: Uint8Array = utf8Encode(AAD_TEXT);
    const props: Array<huks.HuksParam> = [
      { tag: huks.HuksTag.HUKS_TAG_ALGORITHM, value: huks.HuksKeyAlg.HUKS_ALG_AES },
      { tag: huks.HuksTag.HUKS_TAG_PURPOSE, value: huks.HuksKeyPurpose.HUKS_KEY_PURPOSE_ENCRYPT },
      { tag: huks.HuksTag.HUKS_TAG_KEY_SIZE, value: huks.HuksKeySize.HUKS_AES_KEY_SIZE_256 },
      { tag: huks.HuksTag.HUKS_TAG_BLOCK_MODE, value: huks.HuksCipherMode.HUKS_MODE_GCM },
      { tag: huks.HuksTag.HUKS_TAG_PADDING, value: huks.HuksKeyPadding.HUKS_PADDING_NONE },
      { tag: huks.HuksTag.HUKS_TAG_NONCE, value: nonce },
      { tag: huks.HuksTag.HUKS_TAG_ASSOCIATED_DATA, value: aad }
    ];
    let handle: number = -1;
    try {
      const session: huks.HuksSessionHandle = await huks.initSession(KEY_ALIAS, { properties: props });
      handle = session.handle;
      const res: huks.HuksReturnResult = await huks.finishSession(handle, {
        properties: props,
        inData: utf8Encode(plain)
      });
      handle = -1;
      if (res.outData === undefined || res.outData.length <= GCM_TAG_BYTES) {
        return '';
      }
      return `huks_v1:${bytesToHex(nonce)}:${bytesToHex(res.outData)}`;
    } catch (error) {
      const e = error as BusinessError;
      console.error(`[avera] HUKS encrypt failed: ${e.code} ${e.message}`);
      if (handle >= 0) {
        try {
          await huks.abortSession(handle, { properties: [] });
        } catch (_ignored) {
          // ignore
        }
      }
      return '';
    }
  }

  static async decrypt(blob: string): Promise<string> {
    if (!blob.startsWith('huks_v1:')) {
      return '';
    }
    const parts: string[] = blob.split(':');
    if (parts.length !== 3) {
      return '';
    }
    const ok: boolean = await SecureVault.ensureKey();
    if (!ok) {
      return '';
    }
    const nonce: Uint8Array = hexToBytes(parts[1]);
    const raw: Uint8Array = hexToBytes(parts[2]);
    if (nonce.length !== 12 || raw.length <= GCM_TAG_BYTES) {
      return '';
    }
    const cipherLen: number = raw.length - GCM_TAG_BYTES;
    const cipherData: Uint8Array = raw.slice(0, cipherLen);
    const aeTag: Uint8Array = raw.slice(cipherLen);
    const aad: Uint8Array = utf8Encode(AAD_TEXT);
    const props: Array<huks.HuksParam> = [
      { tag: huks.HuksTag.HUKS_TAG_ALGORITHM, value: huks.HuksKeyAlg.HUKS_ALG_AES },
      { tag: huks.HuksTag.HUKS_TAG_PURPOSE, value: huks.HuksKeyPurpose.HUKS_KEY_PURPOSE_DECRYPT },
      { tag: huks.HuksTag.HUKS_TAG_KEY_SIZE, value: huks.HuksKeySize.HUKS_AES_KEY_SIZE_256 },
      { tag: huks.HuksTag.HUKS_TAG_BLOCK_MODE, value: huks.HuksCipherMode.HUKS_MODE_GCM },
      { tag: huks.HuksTag.HUKS_TAG_PADDING, value: huks.HuksKeyPadding.HUKS_PADDING_NONE },
      { tag: huks.HuksTag.HUKS_TAG_NONCE, value: nonce },
      { tag: huks.HuksTag.HUKS_TAG_ASSOCIATED_DATA, value: aad },
      { tag: huks.HuksTag.HUKS_TAG_AE_TAG, value: aeTag }
    ];
    let handle: number = -1;
    try {
      const session: huks.HuksSessionHandle = await huks.initSession(KEY_ALIAS, { properties: props });
      handle = session.handle;
      const res: huks.HuksReturnResult = await huks.finishSession(handle, {
        properties: props,
        inData: cipherData
      });
      handle = -1;
      if (res.outData === undefined) {
        return '';
      }
      return utf8Decode(res.outData);
    } catch (error) {
      const e = error as BusinessError;
      console.error(`[avera] HUKS decrypt failed: ${e.code} ${e.message}`);
      if (handle >= 0) {
        try {
          await huks.abortSession(handle, { properties: [] });
        } catch (_ignored) {
          // ignore
        }
      }
      return '';
    }
  }

  /** 将 Token 用 HUKS 加密写入 Preferences，同时清除历史明文键。 */
  static async saveToken(store: preferences.Preferences | undefined, token: string, legacyKey: string): Promise<void> {
    if (store === undefined) {
      return;
    }
    try {
      // 绝不保留明文键
      store.deleteSync(legacyKey);
      if (token.length === 0) {
        store.deleteSync(PREF_ENC_TOKEN);
        await store.flush();
        return;
      }
      const enc: string = await SecureVault.encrypt(token);
      if (enc.length > 0) {
        store.putSync(PREF_ENC_TOKEN, enc);
        await store.flush();
      }
    } catch (error) {
      const e = error as BusinessError;
      console.error(`[avera] vault saveToken: ${e.code} ${e.message}`);
    }
  }

  /** 启动读取：优先解密 HUKS 密文；如发现旧版明文则自动迁移进 HUKS 并擦除明文。 */
  static async loadToken(store: preferences.Preferences | undefined, legacyKey: string): Promise<string> {
    if (store === undefined) {
      return '';
    }
    try {
      const enc: string = store.getSync(PREF_ENC_TOKEN, '') as string;
      if (enc.length > 0) {
        const dec: string = await SecureVault.decrypt(enc);
        if (dec.length > 0) {
          return dec;
        }
      }
      const legacy: string = store.getSync(legacyKey, '') as string;
      if (legacy.length > 0) {
        await SecureVault.saveToken(store, legacy, legacyKey);
        return legacy;
      }
    } catch (error) {
      const e = error as BusinessError;
      console.error(`[avera] vault loadToken: ${e.code} ${e.message}`);
    }
    return '';
  }
}
