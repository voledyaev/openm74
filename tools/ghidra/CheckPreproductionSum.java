/* Replay the incremental byte-sum dispatch on the reviewed preproduction ROM.
 * @category openm74
 */
public class CheckPreproductionSum extends CheckResetPreparation {
    static final long STATE = 0xe00c04, OFFSET = 0xc234, PAGE = 0xc236, SUM = 0xbc2c;
    static final long ENTRY = 0xc29c6e;

    int readWord(Run r, long address) {
        byte[] bytes = r.mem(address, 2);
        return (bytes[0] & 255) | ((bytes[1] & 255) << 8);
    }

    void testStep(Run r, int state, int offset, int page) throws Exception {
        r.word(STATE, state);
        r.word(OFFSET, offset);
        r.word(PAGE, page);
        r.word(SUM, 0xffef);
        int value = getByte(toAddr(((long) page << 14) | (offset & 0x3fff))) & 255;
        r.invoke(ENTRY, 40);
        boolean active = state <= 34;
        int expectedSum = (0xffef + (active ? value : 0)) & 0xffff;
        require(readWord(r, SUM) == expectedSum, "accumulator, state " + state);
        require(readWord(r, OFFSET) == ((offset + (active ? 1 : 0)) & 0xffff), "offset");
        require(readWord(r, PAGE) == page && readWord(r, STATE) == state, "page/state");
    }

    void testOffsetCycle(Run r) throws Exception {
        r.word(STATE, 0x19);
        r.word(OFFSET, 0xaa55);
        r.word(PAGE, 0x321);
        r.word(SUM, 0xf00d);
        r.cpu.writeRegister("CSP", 0xc1);
        r.pc(0xc16e58);
        while (r.pc() != 0xc16e76) {
            require(r.pc() >= 0xc16e58 && r.pc() < 0xc16e76 && r.step(), "initializer");
        }
        require(readWord(r, SUM) == 0 && readWord(r, OFFSET) == 0 &&
                r.mem(STATE, 1)[0] == 0 && readWord(r, PAGE) == 0x300, "initial state");
        r.cpu.writeRegister("CSP", 0xc2);
        int expected = 0;
        for (int i = 0; i < 0x10002; i++) {
            expected = (expected + (getByte(toAddr(0xc00000 + (i & 0x3fff))) & 255)) & 0xffff;
            r.invoke(ENTRY, 40);
            require(readWord(r, SUM) == expected && readWord(r, OFFSET) == ((i + 1) & 0xffff) &&
                    r.mem(STATE, 1)[0] == 0 && readWord(r, PAGE) == 0x300, "iteration " + i);
            if (i == 0x3fff) require(expected == 0x16c0, "stock page sum");
        }
    }

    public void run() throws Exception {
        require("dcbe56fe371c777fb6523274244d5a3bb5badddaf471cde6fab28d13dbfe90ce"
                .equals(currentProgram.getExecutableSHA256()), "expected stock I414DA01");
        decode(ENTRY, 0xc2a28a);
        decode(0xc16e58, 0xc16e76);
        try (Run r = new Run()) {
            r.put(0, new byte[65536]);
            r.word(0xff1e, 0xffff);
            r.cpu.writeRegister("DPP1", 0x320);
            r.cpu.writeRegister("CSP", 0xc2);
            for (int state = 0; state < 35; state++) {
                for (int offset : new int[]{0, 1, 0x3ffe, 0x3fff, 0x4000, 0xffff}) {
                    testStep(r, state, offset, 0x300 + state);
                }
            }
            for (int state = 35; state < 256; state++) testStep(r, state, 1, 0x300);
            // Distinguish the independent page word from the dispatch index.
            testStep(r, 0, 0x123, 0x321);
            testOffsetCycle(r);
            println("PREPRODUCTION_SUM_PASS active=210 inactive=221 independent_page=1 consecutive=65538");
        }
    }
}
