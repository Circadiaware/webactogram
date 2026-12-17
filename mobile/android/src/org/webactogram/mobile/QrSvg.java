package org.webactogram.mobile;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/** Dependency-free QR version 3-L byte-mode encoder and inert SVG renderer, matching desktop digital.qr. */
public final class QrSvg {
    private static final int VERSION = 3;
    private static final int SIZE = 17 + 4 * VERSION;
    private static final int DATA_CODEWORDS = 55;
    private static final int ECC_CODEWORDS = 15;
    private static final int[] GF_EXP = new int[512];
    private static final int[] GF_LOG = new int[256];

    static {
        int value = 1;
        for (int i = 0; i < 255; i++) {
            GF_EXP[i] = value;
            GF_LOG[value] = i;
            value <<= 1;
            if ((value & 0x100) != 0) value ^= 0x11D;
        }
        for (int i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
    }

    private QrSvg() {}

    private static int gfMul(int a, int b) {
        if (a == 0 || b == 0) return 0;
        return GF_EXP[GF_LOG[a] + GF_LOG[b]];
    }

    private static int[] rsGenerator(int degree) {
        int[] poly = new int[]{1};
        for (int i = 0; i < degree; i++) {
            int root = GF_EXP[i];
            int[] next = new int[poly.length + 1];
            for (int j = 0; j < poly.length; j++) {
                next[j] ^= poly[j];
                next[j + 1] ^= gfMul(poly[j], root);
            }
            poly = next;
        }
        return poly;
    }

    private static int[] rsEcc(int[] data, int degree) {
        int[] generator = rsGenerator(degree);
        int[] remainder = new int[data.length + degree];
        System.arraycopy(data, 0, remainder, 0, data.length);
        for (int i = 0; i < data.length; i++) {
            int factor = remainder[i];
            if (factor != 0) {
                for (int j = 1; j < generator.length; j++) remainder[i + j] ^= gfMul(generator[j], factor);
            }
        }
        int[] out = new int[degree];
        System.arraycopy(remainder, data.length, out, 0, degree);
        return out;
    }

    private static int formatBits(int eccBits, int mask) {
        int data = (eccBits << 3) | mask;
        int rem = data << 10;
        for (int i = 0; i < 5; i++) {
            int bitLength = Integer.SIZE - Integer.numberOfLeadingZeros(rem);
            if (bitLength >= 11) rem ^= 0x537 << (bitLength - 11);
        }
        return (((data << 10) | rem) ^ 0x5412) & 0x7FFF;
    }

    private static void put(List<Integer> bits, int value, int length) {
        for (int shift = length - 1; shift >= 0; shift--) bits.add((value >> shift) & 1);
    }

    public static boolean[][] encodeMatrix(String text) {
        byte[] bytes = text.getBytes(StandardCharsets.UTF_8);
        if (bytes.length > 53) throw new IllegalArgumentException("pairing QR payload exceeds version 3-L byte capacity");
        List<Integer> bits = new ArrayList<>();
        put(bits, 0b0100, 4);
        put(bits, bytes.length, 8);
        for (byte b : bytes) put(bits, b & 0xff, 8);
        int capacityBits = DATA_CODEWORDS * 8;
        if (bits.size() > capacityBits) throw new IllegalArgumentException("pairing QR payload too long");
        int terminator = Math.min(4, capacityBits - bits.size());
        for (int i = 0; i < terminator; i++) bits.add(0);
        while (bits.size() % 8 != 0) bits.add(0);
        List<Integer> codewordsList = new ArrayList<>();
        for (int i = 0; i < bits.size(); i += 8) {
            int value = 0;
            for (int j = 0; j < 8; j++) value = (value << 1) | bits.get(i + j);
            codewordsList.add(value);
        }
        int padIndex = 0;
        while (codewordsList.size() < DATA_CODEWORDS) {
            codewordsList.add((padIndex % 2 == 0) ? 0xEC : 0x11);
            padIndex++;
        }
        int[] codewords = new int[codewordsList.size()];
        for (int i = 0; i < codewords.length; i++) codewords[i] = codewordsList.get(i);
        int[] ecc = rsEcc(codewords, ECC_CODEWORDS);
        List<Integer> stream = new ArrayList<>();
        for (int value : codewords) for (int shift = 7; shift >= 0; shift--) stream.add((value >> shift) & 1);
        for (int value : ecc) for (int shift = 7; shift >= 0; shift--) stream.add((value >> shift) & 1);

        int size = SIZE;
        boolean[][] matrix = new boolean[size][size];
        boolean[][] reserved = new boolean[size][size];
        finder(matrix, reserved, 0, 0);
        finder(matrix, reserved, 0, size - 7);
        finder(matrix, reserved, size - 7, 0);
        for (int i = 8; i < size - 8; i++) {
            setModule(matrix, reserved, 6, i, i % 2 == 0);
            setModule(matrix, reserved, i, 6, i % 2 == 0);
        }
        int center = 22;
        for (int dr = -2; dr <= 2; dr++) {
            for (int dc = -2; dc <= 2; dc++) {
                int dist = Math.max(Math.abs(dr), Math.abs(dc));
                setModule(matrix, reserved, center + dr, center + dc, dist == 0 || dist == 2);
            }
        }
        setModule(matrix, reserved, 4 * VERSION + 9, 8, true);
        int fmt = formatBits(0b01, 0);
        for (int i = 0; i < 15; i++) {
            boolean bit = ((fmt >> i) & 1) == 1;
            if (i < 6) setModule(matrix, reserved, i, 8, bit);
            else if (i < 8) setModule(matrix, reserved, i + 1, 8, bit);
            else setModule(matrix, reserved, size - 15 + i, 8, bit);
            if (i < 8) setModule(matrix, reserved, 8, size - i - 1, bit);
            else if (i < 9) setModule(matrix, reserved, 8, 15 - i - 1 + 1, bit);
            else setModule(matrix, reserved, 8, 15 - i - 1, bit);
        }
        int bitIndex = 0;
        boolean upward = true;
        int col = size - 1;
        while (col > 0) {
            if (col == 6) col -= 1;
            for (int step = 0; step < size; step++) {
                int row = upward ? size - 1 - step : step;
                for (int c : new int[]{col, col - 1}) {
                    if (reserved[row][c]) continue;
                    int bit = bitIndex < stream.size() ? stream.get(bitIndex) : 0;
                    bitIndex++;
                    if ((row + c) % 2 == 0) bit ^= 1;
                    matrix[row][c] = bit == 1;
                }
            }
            col -= 2;
            upward = !upward;
        }
        return matrix;
    }

    private static void setModule(boolean[][] matrix, boolean[][] reserved, int row, int col, boolean dark) {
        if (row >= 0 && row < SIZE && col >= 0 && col < SIZE) {
            matrix[row][col] = dark;
            reserved[row][col] = true;
        }
    }

    private static void reserve(boolean[][] reserved, int row, int col) {
        if (row >= 0 && row < SIZE && col >= 0 && col < SIZE) reserved[row][col] = true;
    }

    private static void finder(boolean[][] matrix, boolean[][] reserved, int top, int left) {
        for (int r = -1; r < 8; r++) for (int c = -1; c < 8; c++) reserve(reserved, top + r, left + c);
        for (int r = 0; r < 7; r++) {
            for (int c = 0; c < 7; c++) {
                boolean dark = r == 0 || r == 6 || c == 0 || c == 6 || (r >= 2 && r <= 4 && c >= 2 && c <= 4);
                setModule(matrix, reserved, top + r, left + c, dark);
            }
        }
    }

    public static String matrixToSvg(boolean[][] matrix, int border, int modulePx) {
        int size = matrix.length;
        int total = size + border * 2;
        int px = total * modulePx;
        StringBuilder sb = new StringBuilder();
        sb.append("<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 ").append(total).append(" ").append(total)
                .append("\" width=\"").append(px).append("\" height=\"").append(px)
                .append("\" role=\"img\" aria-label=\"Local pairing QR code\">")
                .append("<rect width=\"").append(total).append("\" height=\"").append(total).append("\" fill=\"#ffffff\"/>")
                .append("<path fill=\"#13201D\" d=\"");
        for (int row = 0; row < size; row++) {
            int col = 0;
            while (col < size) {
                if (!matrix[row][col]) { col++; continue; }
                int start = col;
                while (col < size && matrix[row][col]) col++;
                sb.append("M").append(row + border).append(",").append(start + border)
                        .append("h").append(col - start).append("v1h-").append(col - start).append("z");
            }
        }
        sb.append("\"/></svg>");
        return sb.toString();
    }

    public static String svg(String text) {
        return matrixToSvg(encodeMatrix(text), 4, 4);
    }
}
