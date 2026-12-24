int clamp(int x, int lo, int hi)
{
  if (hi < lo)
    return lo;
  if (lo > x)
    return lo;
  if (hi < x)
    return hi;
  return x;
}


