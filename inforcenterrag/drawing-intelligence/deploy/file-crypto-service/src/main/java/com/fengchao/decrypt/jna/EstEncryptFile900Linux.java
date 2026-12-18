package com.fengchao.decrypt.jna;

import com.sun.jna.Library;
import com.sun.jna.Native;

/**
 * EST Linux CDG900 文件加解密 SO 绑定（路径/缓冲解密为主）。
 * SO 默认：/usr/lib/libfilelock900.so ；授权文件常见：/opt/filelocklic.dat
 */
public class EstEncryptFile900Linux {

    public interface EstFileAPILibrary extends Library {
        int EstReqServerKey(String key, String p, String prefix);

        int EstInitKeys(String p);

        int EstIsEncryptLockFile(String pFileName, String p);

        int EstDecryptLockFile(String pFileName, int elevel, String prefixi);

        int EstIsEncryptBuffer(byte[] pBlock, String p);

        int EstIsEncryptBuffer900(byte[] pBlock, String p);

        int EstIsEncryptBuffer820(byte[] pBlock, String p);

        int EstDecryptLockFileBuffer(byte[] FileBuffer, int lnOffset, int length, byte[] decryptBuffer, String p);
    }

    private final EstFileAPILibrary api;

    public EstEncryptFile900Linux(String libraryPath) {
        this.api = Native.load(libraryPath, EstFileAPILibrary.class);
    }

    public int EstReqServerKey(String secServerUrl, String clientIp) {
        return api.EstReqServerKey(secServerUrl, clientIp, null);
    }

    public int EstInitKeys() {
        return api.EstInitKeys(null);
    }

    public int EstIsEncryptLockFile(String pFileName) {
        return api.EstIsEncryptLockFile(pFileName, null);
    }

    public int EstDecryptLockFile(String pFileName) {
        return api.EstDecryptLockFile(pFileName, 0, null);
    }

    public int EstIsEncryptBuffer(byte[] pBlock) {
        return api.EstIsEncryptBuffer(pBlock, null);
    }

    public int EstIsEncryptBuffer900(byte[] pBlock) {
        return api.EstIsEncryptBuffer900(pBlock, null);
    }

    public int EstIsEncryptBuffer820(byte[] pBlock) {
        return api.EstIsEncryptBuffer820(pBlock, null);
    }

    public int EstDecryptLockFileBuffer(byte[] fileBuffer, int lnOffset, int length, byte[] returnData) {
        return api.EstDecryptLockFileBuffer(fileBuffer, lnOffset, length, returnData, null);
    }
}
