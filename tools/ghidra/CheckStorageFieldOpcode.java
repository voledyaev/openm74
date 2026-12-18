// Decode the storage-field page override and its single memory access. No p-code execution or device I/O.
// @category openm74
import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSet;
import ghidra.program.model.listing.Instruction;

public class CheckStorageFieldOpcode extends GhidraScript {
    @Override
    public void run() throws Exception {
        println("IMAGE_SHA256=" + currentProgram.getExecutableSHA256());
        Address start = toAddr(0xC13FFC);
        Address opcode = toAddr(0xC13FFE);
        AddressSet window = new AddressSet(start, toAddr(0xC14005));
        new DisassembleCommand(start, window, false).applyTo(currentProgram, monitor);
        Instruction prefix = getInstructionAt(start);
        if (prefix == null || prefix.getLength() != 2) {
            throw new IllegalStateException("missing two-byte prefix");
        }
        new DisassembleCommand(opcode, window, false).applyTo(currentProgram, monitor);
        Instruction ins = getInstructionAt(opcode);
        if (ins == null) {
            println("STORAGE_FIELD_RESULT=undecoded");
            return;
        }
        println("STORAGE_FIELD_RESULT=" + ins + " length=" + ins.getLength());
        Address access = opcode.add(ins.getLength());
        new DisassembleCommand(access, window, false).applyTo(currentProgram, monitor);
        Instruction cmp = getInstructionAt(access);
        if (cmp == null) {
            throw new IllegalStateException("missing memory access");
        }
        println("STORAGE_FIELD_ACCESS=" + cmp + " length=" + cmp.getLength());
    }
}
