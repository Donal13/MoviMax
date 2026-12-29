// MoviMax.exe: runs the Python from the folder "runtime" inside this process, so that MoviMax
// has its own name and icon in the taskbar and in the list of running programs.

using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

static class Launcher
{
    const uint LoadWithAlteredSearchPath = 8;       // finds what the DLL needs beside it
    const uint IconError = 0x10;

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadLibraryEx(string path, IntPtr reserved, uint flags);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBox(IntPtr owner, string text, string title, uint type);

    [DllImport(Build.Python, CharSet = CharSet.Unicode, CallingConvention = CallingConvention.Cdecl)]
    static extern int Py_Main(int count, string[] arguments);

    [STAThread]     // or dropping files on the window wouldn't work
    static int Main(string[] arguments)
    {
        string program = Assembly.GetExecutingAssembly().Location;
        string folder = Path.GetDirectoryName(program);
        if (LoadLibraryEx(Path.Combine(folder, "runtime", Build.Python), IntPtr.Zero,
                          LoadWithAlteredSearchPath) == IntPtr.Zero)
        {
            MessageBox(IntPtr.Zero, "Part of MoviMax is missing. Please install it again.",
                       "MoviMax", IconError);
            return 1;
        }
        var all = new List<string> { program, Path.Combine(folder, "app", "video_editor.py") };
        all.AddRange(arguments);
        return Py_Main(all.Count, all.ToArray());
    }
}
