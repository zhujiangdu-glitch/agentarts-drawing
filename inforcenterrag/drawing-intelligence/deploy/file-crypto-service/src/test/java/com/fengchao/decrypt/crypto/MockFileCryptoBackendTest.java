package com.fengchao.decrypt.crypto;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class MockFileCryptoBackendTest {

    @TempDir
    Path tmp;

    @Test
    void inspectAndDecryptMockCipher() throws Exception {
        MockFileCryptoBackend backend = new MockFileCryptoBackend();
        backend.initKeys();
        assertTrue(backend.ready());

        Path plain = tmp.resolve("a.txt");
        Files.writeString(plain, "plain");
        InspectResult pi = backend.inspect(plain);
        assertFalse(pi.isEncrypted());

        Path enc = tmp.resolve("draw.dwg.cdgenc");
        Files.writeString(enc, "cipher-bytes");
        InspectResult ei = backend.inspect(enc);
        assertTrue(ei.isEncrypted());

        Path out = tmp.resolve("out/draw.dwg");
        DecryptResult dr = backend.decryptTo(enc, out);
        assertTrue(dr.isEncrypted());
        assertTrue(dr.isDecrypted());
        assertTrue(Files.exists(out));
        assertEquals("cipher-bytes", Files.readString(out));
    }
}
