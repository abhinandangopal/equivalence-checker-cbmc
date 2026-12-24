int clamp(int x, int lo, int hi)
{
  if (!(lo > hi))
  {
  }
  else
    return lo;
  if (!(x < lo))
  {
  }
  else
    return lo;
  if (!(x > hi))
  {
  }
  else
    return hi;
  return x;
}


