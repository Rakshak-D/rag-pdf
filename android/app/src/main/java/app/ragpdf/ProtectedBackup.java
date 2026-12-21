package app.ragpdf;

import java.io.*;
import java.security.*;
import java.util.Arrays;
import javax.crypto.*;
import javax.crypto.spec.*;

/** Small password-protected backups only. Authenticate all bytes before any restore writes. */
final class ProtectedBackup {
    private static final byte[] MAGIC={'R','A','G','A','1'};
    private static final int LIMIT=16*1024*1024;

    static final class TooLarge extends IOException {}

    interface Destination { OutputStream open() throws IOException; }
    interface Snapshot { void write(OutputStream stream) throws Exception; }

    static void save(File cache,char[] password,Destination destination,Snapshot snapshot) throws Exception {
        if (password.length==0) {
            try (OutputStream raw=destination.open()) { snapshot.write(raw); }
            return;
        }
        // Do not truncate a document until the full authenticated ciphertext exists.
        File staged=File.createTempFile("encrypted-", ".tmp",cache);
        try {
            try (OutputStream raw=new FileOutputStream(staged);
                 OutputStream encrypted=writer(raw,password)) {
                snapshot.write(encrypted);
            }
            try (InputStream input=new FileInputStream(staged);
                 OutputStream output=destination.open()) {
                input.transferTo(output);
            }
        } finally { staged.delete(); }
    }

    private static Cipher cipher(int mode,char[] password,byte[] salt,byte[] iv) throws GeneralSecurityException {
        PBEKeySpec spec=new PBEKeySpec(password,salt,600000,256);
        try {
            byte[] key=SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).getEncoded();
            try {
                Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
                cipher.init(mode,new SecretKeySpec(key,"AES"),new GCMParameterSpec(128,iv));
                cipher.updateAAD(MAGIC);
                return cipher;
            } finally { Arrays.fill(key,(byte)0); }
        } finally { spec.clearPassword(); }
    }

    static OutputStream writer(OutputStream raw,char[] password) throws Exception {
        if (password.length==0) return raw;
        byte[] salt=new byte[16],iv=new byte[12];
        SecureRandom rng=new SecureRandom();
        rng.nextBytes(salt); rng.nextBytes(iv);
        Cipher c=cipher(Cipher.ENCRYPT_MODE,password,salt,iv);
        raw.write(MAGIC); raw.write(salt); raw.write(iv);
        return new FilterOutputStream(new CipherOutputStream(raw,c)) {
            int remaining=LIMIT;
            @Override public void write(byte[] bytes,int start,int count) throws IOException {
                if ((remaining-=count)<0) throw new TooLarge();
                out.write(bytes,start,count);
            }
            @Override public void write(int b) throws IOException {
                if (--remaining<0) throw new TooLarge();
                out.write(b);
            }
        };
    }

    static InputStream reader(InputStream raw,char[] password) throws Exception {
        if (password.length==0) return raw;
        DataInputStream stream=new DataInputStream(raw);
        byte[] magic=new byte[5],salt=new byte[16],iv=new byte[12];
        stream.readFully(magic); stream.readFully(salt); stream.readFully(iv);
        if (!Arrays.equals(magic,MAGIC)) throw new IOException();
        byte[] bytes=stream.readNBytes(LIMIT+17);
        if (bytes.length>LIMIT+16) throw new TooLarge();
        return new ByteArrayInputStream(cipher(Cipher.DECRYPT_MODE,password,salt,iv).doFinal(bytes));
    }
}