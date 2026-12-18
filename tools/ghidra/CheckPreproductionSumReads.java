// Bound page-2 application-data reads in I414DA01; no peripheral or ECU I/O.
// @category openm74
import ghidra.app.emulator.MemoryAccessFilter;
import ghidra.program.model.address.AddressSpace;

public class CheckPreproductionSumReads extends CheckResetPreparation {
    static final long SUM = 0xbc2c, NEIGHBOR = 0xbc2a;

    class Watch extends MemoryAccessFilter {
        int neighborReads, sumReads, sumWrites;
        long observed = -1;
        boolean wordAccess;
        boolean overlaps(long at, int size, long base) {
            return at < base + 2 && base < at + size;
        }
        protected void processRead(AddressSpace space, long at, int size, byte[] bytes) {
            if (!space.equals(currentProgram.getAddressFactory().getDefaultAddressSpace())) return;
            if (overlaps(at, size, NEIGHBOR)) neighborReads++;
            if (overlaps(at, size, SUM)) sumReads++;
            if (wordAccess && at < 0x10000 && size == 2) observed = at;
        }
        protected void processWrite(AddressSpace space, long at, int size, byte[] bytes) {
            if (space.equals(currentProgram.getAddressFactory().getDefaultAddressSpace())
                    && overlaps(at, size, SUM)) sumWrites++;
        }
    }

    void indexed(long start, long load, long input, int base) throws Exception {
        decode(start,load+4);
        try (Run r=fixture(0)) {
            Watch watch=new Watch();
            r.cpu.getEmulator().addMemoryAccessFilter(watch);
            for (int value=0; value<256; value++) {
                r.put(input,new byte[]{(byte)value});
                r.pc(start);
                watch.observed=-1;
                while(r.pc()!=load) {
                    require(r.pc()>=start && r.pc()<load && r.step(),"indexed prefix");
                }
                watch.wordAccess=true;
                require(r.step(),"indexed load");
                watch.wordAccess=false;
                require(watch.observed==base+2*value,"unexpected address "+watch.observed);
            }
            watch.dispose();
            require(watch.sumReads==0 && watch.sumWrites==0,"indexed accumulator access");
            println("INDEX_RESULT="+Long.toHexString(load)+","+Integer.toHexString(base)+","
                    +Integer.toHexString(base+511));
        }
    }

    void laterIndexed() throws Exception {
        // The first byte-derived R12 is reused by another load later in the function.
        decode(0xc1b43a,0xc1b7d8);
        decode(0xc54472,0xc5448a);
        try (Run r=fixture(0)) {
            r.cpu.writeRegister("r15",0xd700);
            Watch watch=new Watch();
            r.cpu.getEmulator().addMemoryAccessFilter(watch);
            for (int value=0;value<256;value++) {
                r.put(0xe00c44,new byte[]{(byte)value});
                r.pc(0xc1b43a);
                long limit=r.steps+1500;
                while(r.pc()!=0xc1b7d4) {
                    long pc=r.pc();
                    require((pc>=0xc1b43a && pc<0xc1b7d4 || pc>=0xc54472 && pc<=0xc54488)
                            && r.steps<limit && r.step(),"later indexed path");
                }
                require(r.reg("r12")==2*value,"retained doubled index");
                watch.observed=-1;
                watch.wordAccess=true;
                require(r.step(),"later index load");
                watch.wordAccess=false;
                require(watch.observed==0xb976+2*value,"later indexed address");
            }
            watch.dispose();
            require(watch.sumReads==0 && watch.sumWrites==0,"later indexed sum access");
            println("INDEX_RESULT=c1b7d4,b976,bb75");
        }
    }

    public void run() throws Exception {
        String hash=currentProgram.getExecutableSHA256();
        require("dcbe56fe371c777fb6523274244d5a3bb5badddaf471cde6fab28d13dbfe90ce".equals(hash),
                "expected stock I414DA01");
        println("IMAGE_SHA256="+hash);
        indexed(0xc1aa7e,0xc1aaa0,0xe00d2a,0xb954);
        indexed(0xc1b43a,0xc1b44e,0xe00c44,0xb97e);
        indexed(0xc30678,0xc30686,0xe00ce2,0xb986);
        indexed(0xc48804,0xc48820,0xe00d4a,0xb9b6);
        laterIndexed();
        decode(0xc4e6ca,0xc4e6d8);
        decode(0xc2a25c,0xc2a264);
        for(int same=0;same<2;same++) for(int acc:new int[]{0,65535}) try(Run r=fixture(0)) {
            int ref=getShort(toAddr(0xc8bd58))&65535;
            r.word(NEIGHBOR,ref^same);
            r.word(SUM,acc);
            Watch watch=new Watch();
            r.cpu.getEmulator().addMemoryAccessFilter(watch);
            r.pc(0xc4e6ca);
            for(int i=0;i<4;i++) require(r.step(),"compare path");
            require(r.pc()==(same==0?0xc4e6e6:0xc4e6d8),"comparison follows neighbor");
            require(watch.neighborReads>0 && watch.sumReads==0 && watch.sumWrites==0,
                    "comparison source");
            watch.dispose();
        }
        try(Run r=fixture(0)) {
            r.word(SUM,65535);
            r.cpu.writeRegister("r11",1);
            Watch watch=new Watch();
            r.cpu.getEmulator().addMemoryAccessFilter(watch);
            r.pc(0xc2a25c);
            require(r.step() && r.step(),"accumulation");
            watch.dispose();
            require(watch.sumReads>0 && watch.sumWrites>0 && (r.dword(SUM)&65535)==0,
                    "accumulator read/write control");
        }
        println("SUM_READS_PASS indexed=1280 comparisons=4 accumulation=1");
    }
}
