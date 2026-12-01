using System;
using System.Globalization;
using System.IO;
using System.Reflection;

// Entry point for the pinned desktop Ice assembly. Its normal setup creates
// both RNGs from the clock. Replace those streams before creating any client.
internal static class SeededIceWindBot
{
    private static int Main(string[] args)
    {
        int seed;
        if (args.Length < 2 || !int.TryParse(args[0], NumberStyles.None,
                                            CultureInfo.InvariantCulture, out seed))
            return 2;
        string[] options = new string[args.Length - 1];
        Array.Copy(args, 1, options, 0, options.Length);
        var assembly = Assembly.LoadFrom(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "WindBot.exe"));
        const BindingFlags methods = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;
        var config = assembly.GetType("WindBot.Config", true);
        var program = assembly.GetType("WindBot.Program", true);
        var decks = assembly.GetType("WindBot.Game.AI.DecksManager", true);
        config.GetMethod("Load", methods).Invoke(null, new object[] { options });
        program.GetMethod("InitDatas", methods).Invoke(null, new object[] {
            Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "cards.cdb")
        });
        program.GetField("Rand", methods).SetValue(null, new Random(seed));
        decks.GetField("_rand", methods).SetValue(null, new Random(seed ^ 0x31f87a25));
        program.GetMethod("RunFromArgs", methods).Invoke(null, null);
        return 0;
    }
}
