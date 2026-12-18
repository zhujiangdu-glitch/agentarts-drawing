package com.fengchao.decrypt.crypto;

import java.nio.file.Path;

public interface FileCryptoBackend {
    String mode();

    boolean ready();

    String readyMessage();

    /** 拉密钥 + Init（native）；mock 直接成功 */
    void initKeys() throws Exception;

    InspectResult inspect(Path file) throws Exception;

    /**
     * 解密到 output 路径。若源文件非密文，应复制/返回明文路径且 decrypted=false。
     * native 路径解密会改写文件内容时，应先复制到 output 再对副本解密，保留源文件。
     */
    DecryptResult decryptTo(Path source, Path output) throws Exception;
}
