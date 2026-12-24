int count_pos(int a[], int n)
{
  int c = 0;
  int i;
  {
    i = 0;
    while (i < n)
    {
      if (a[i] > 0)
        c = c + 1;
      i++;
    }

  }
  return c;
}


