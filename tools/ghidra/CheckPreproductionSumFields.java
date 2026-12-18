/* Replay one initializer record at a time against guarded emulated RAM.
 * @category openm74
 */
import java.util.Arrays;

public class CheckPreproductionSumFields extends CheckResetPreparation {
    void checkRecord(int record, int address, int length, int helper, int source)
            throws Exception {
        try (Run r = new Run()) {
            byte[] scratch = new byte[length + 2];
            Arrays.fill(scratch, (byte) 0xa5);
            r.put(address - 1, scratch);
            r.put(0xd700, new byte[256]);
            r.cpu.writeRegister("r15", 0xd800);
            r.cpu.writeRegister("r6", record & 0xffff);
            r.cpu.writeRegister("r7", 0xc5);
            r.cpu.writeRegister("CSP", 0xc4);
            r.pc(0xc4b372);
            long call = source == 0 ? 0xc4b3e0 : 0xc4b3ba;
            while (r.pc() != call) {
                require(r.steps < 40 && r.step(), "record dispatch");
            }
            long target = r.reg("r10") << 16 | r.reg("r9");
            require(target == helper, "callback table");
            require((r.reg("r5") << 16 | r.reg("r4")) == address, "destination");
            require((r.reg("r3") << 16 | r.reg("r2")) == length, "length");
            if (source != 0) {
                require((r.reg("r12") << 16 | r.reg("r11")) == source, "source");
            }
            // The stock thunk pushes R10:R9 then RETS. Enter that selected callback
            // directly so the parent CALLS/RETS shim does not intercept the thunk.
            r.cpu.writeRegister("CSP", 0xc5);
            r.invoke(target, 20L + 15L * length);
            require(r.mem(address - 1, 1)[0] == (byte) 0xa5, "lower guard");
            require(r.mem(address + length, 1)[0] == (byte) 0xa5, "upper guard");
            byte[] expected = new byte[length];
            if (source != 0) {
                require(currentProgram.getMemory().getBytes(toAddr(source), expected) == length,
                        "stock copy source");
            }
            require(Arrays.equals(expected, r.mem(address, length)), "payload");
        }
    }

    void checkInstruction(long start, long end, long at, String expected) throws Exception {
        decode(start, end);
        require(getInstructionAt(toAddr(at)).toString().equalsIgnoreCase(expected),
                "entry-alias instruction at " + Long.toHexString(at));
    }

    void verifySegmentSum() throws Exception {
        decode(0xc16dc0, 0xc16dcc);
        decode(0xc49d44, 0xc49e32);
        decode(0xc4e6ca, 0xc4e6d8);
        try (Run r = new Run()) {
            r.cpu.writeRegister("CSP", 0xc1);
            r.word(0xbc2a, 0xaaaa);
            r.word(0xbc2c, 0x5aa5);
            r.pc(0xc16dc0);
            require(r.step() && r.pc() == 0xc49d44, "sum call");
            int total = 0;
            for (int segment = 0xc0; segment <= 0xc8; segment++) {
                long loop = 0xc49d50 + 26L * (segment - 0xc0);
                int last = segment == 0xc0 ? 0xefff : segment == 0xc8 ? 0xbfff : 0xffff;
                while (r.pc() != loop) {
                    require(r.pc() < loop && r.pc() >= loop - 12 && r.step(), "loop setup");
                }
                require(r.reg("r12") == segment && r.reg("r11") == 0 && r.reg("r13") == last,
                        "stock loop registers");
                byte[] bytes = new byte[last + 1];
                require(currentProgram.getMemory().getBytes(toAddr((long)segment << 16), bytes)
                        == bytes.length, "read complete source segment");
                for (byte value : bytes) total = (total + (value & 255)) & 65535;
                long endSteps = r.steps + 8L * bytes.length;
                while (r.steps < endSteps) {
                    require(r.pc() >= loop && r.pc() < loop + 16 && r.step(), "unexpected sum path");
                }
                require(r.pc() == loop + 16 && r.reg("r2") == total, "segment sum or exit");
            }
            require(total == 0x2af9, "stock sum");
            long returnLimit = r.steps + 10;
            while (r.pc() != 0xc16dcc) {
                require(r.steps < returnLimit && r.step(), "return and store");
            }
            require((r.dword(0xbc2a) & 0xffffffffL) == 0x5aa52af9L, "two RAM words");
            r.cpu.writeRegister("DPP2", 0x322);
            r.cpu.writeRegister("CSP", 0xc4);
            for (int value : new int[]{total, 0x862b}) {
                r.word(0xbc2a, value);
                r.pc(0xc4e6ca);
                for (int n = 0; n < 4; n++) require(r.step(), "native comparison");
                require(r.reg("r13") == 0x862b, "stock field load");
                require(r.pc() == (value == 0x862b ? 0xc4e6e6 : 0xc4e6d8), "equality branch");
            }
        }
    }

    public void run() throws Exception {
        require("dcbe56fe371c777fb6523274244d5a3bb5badddaf471cde6fab28d13dbfe90ce"
                .equals(currentProgram.getExecutableSHA256()), "expected stock I414DA01");
        verifySegmentSum();
        checkInstruction(0xc02170, 0xc0217c, 0xc02174, "jmps 0xc51c6e");
        checkInstruction(0xc35766, 0xc35774, 0xc3576e, "bclr 0xfd38.0x6");
        checkInstruction(0xc21958, 0xc21968, 0xc2195e, "bclr 0xfdb8.0x6");
        checkInstruction(0xc3c108, 0xc3c118, 0xc3c110, "bclr 0xfdb8.0x6");
        checkInstruction(0xc3c1c0, 0xc3c1d0, 0xc3c1c8, "bclr 0xfdb8.0x6");
        decode(0xc4b36a, 0xc4b3e4);
        decode(0xc53c36, 0xc53c58);
        decode(0xc5445a, 0xc54472);
        decode(0xc53b24, 0xc53b4a);
        checkRecord(0xc57a48, 0xbb98, 0x467, 0xc53c36, 0);
        checkRecord(0xc578a4, 0xc234, 0x38, 0xc5445a, 0);
        checkRecord(0xc57ac6, 0xe00be2, 0x212, 0xc53c36, 0);
        checkRecord(0xc57a3a, 0xbb96, 2, 0xc53b24, 0xc0edde);
        println("PREPRODUCTION_FIELDS_PASS clears=3 adjacent_copy=1 guards=8 entry_aliases=5 native_sum_bytes=569344 comparisons=2");
    }
}
